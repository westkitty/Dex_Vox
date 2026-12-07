import AppKit
import AVFoundation
import CoreMedia
import Darwin
import Foundation
import OSLog
import SwiftUI

private let audioLog = Logger(subsystem:"ca.westcat.dex-vox", category:"audio")
private let protocolName = "tiger-pcm-v2"
private let warmMessage = "Big Mac is warming up the local voice models."
private func localPort() -> UInt16? {
    let fd = socket(AF_INET, SOCK_STREAM, 0)
    guard fd >= 0 else { return nil }
    defer { close(fd) }
    var address = sockaddr_in()
    address.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
    address.sin_family = sa_family_t(AF_INET)
    address.sin_addr = in_addr(s_addr: inet_addr("127.0.0.1"))
    var len = socklen_t(MemoryLayout<sockaddr_in>.size)
    let bound = withUnsafePointer(to: &address) {
        $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { bind(fd,$0,len) }
    }
    if bound != 0 { return nil }
    let result = withUnsafeMutablePointer(to: &address) {
        $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { getsockname(fd,$0,&len) }
    }
    return result == 0 ? UInt16(bigEndian: address.sin_port) : nil
}

private final class MicCapture: NSObject, AVCaptureAudioDataOutputSampleBufferDelegate {
    private let queue=DispatchQueue(label:"ca.westcat.tiger.capture")
    private let session=AVCaptureSession()
    private let deliver: @Sendable (Data,Double)->Void
    private var converter:AVAudioConverter?
    private var original:AVAudioFormat?
    private var cancelled=false
    private let destination=AVAudioFormat(commonFormat:.pcmFormatInt16,sampleRate:16000,channels:1,interleaved:true)!

    init(deliver:@escaping @Sendable (Data,Double)->Void) throws {
        self.deliver=deliver
        super.init()
        guard let device=AVCaptureDevice.default(for:.audio) else {throw NSError(domain:"TigerMic",code:1)}
        let input=try AVCaptureDeviceInput(device:device), output=AVCaptureAudioDataOutput()
        guard session.canAddInput(input),session.canAddOutput(output) else {throw NSError(domain:"TigerMic",code:2)}
        session.addInput(input);session.addOutput(output)
        output.setSampleBufferDelegate(self,queue:queue)
    }
    func start(_ completion:@escaping @Sendable (Bool)->Void) {
        queue.async { [self] in
            guard !cancelled else {return}
            session.startRunning()
            completion(session.isRunning)
        }
    }
    func stop() {
        queue.async { [self] in cancelled=true; if session.isRunning {session.stopRunning()} }
    }
    func captureOutput(_ output:AVCaptureOutput,didOutput sample:CMSampleBuffer,from connection:AVCaptureConnection) {
        guard !cancelled,let description=CMSampleBufferGetFormatDescription(sample),
              let asbd=CMAudioFormatDescriptionGetStreamBasicDescription(description),
              let source=AVAudioFormat(streamDescription:asbd) else{return}
        let frames=CMSampleBufferGetNumSamples(sample)
        guard frames>0,let buffer=AVAudioPCMBuffer(pcmFormat:source,frameCapacity:AVAudioFrameCount(frames)) else{return}
        buffer.frameLength=AVAudioFrameCount(frames)
        guard CMSampleBufferCopyPCMDataIntoAudioBufferList(sample,at:0,frameCount:Int32(frames),into:buffer.mutableAudioBufferList)==0 else{return}
        if original != source {
            original=source; converter=AVAudioConverter(from:source,to:destination)
        }
        let cap=AVAudioFrameCount(ceil(Double(frames)*16000/source.sampleRate))+32
        guard let converter,let out=AVAudioPCMBuffer(pcmFormat:destination,frameCapacity:cap) else{return}
        var err:NSError?, fed=false
        _=converter.convert(to:out,error:&err) { _,status in
            if fed {status.pointee = .noDataNow;return nil}
            fed=true;status.pointee = .haveData;return buffer
        }
        guard err==nil,out.frameLength>0,let x=out.int16ChannelData?[0] else{return}
        var peak:Float=0
        for j in stride(from:0,to:Int(out.frameLength),by:12) {peak=max(peak,abs(Float(x[j]))/32768)}
        deliver(Data(bytes:x,count:Int(out.frameLength)*2),Double(peak))
    }
}

@MainActor final class Conversation: ObservableObject {
    @Published var state = "Disconnected"
    @Published var detail = "Your microphone is off."
    @Published var running = false
    @Published var muted = false
    @Published var level: Double = 0
    @Published var transcript = [String]()
    @Published var speakingVoice = "Diagnostic voice · not approved Tiger"
    @Published var reference: String? = nil
    private var sessionID = UserDefaults.standard.string(forKey:"TigerSession") ?? UUID().uuidString.lowercased()
    private var process: Process?, sshInput: Pipe?, ws: URLSessionWebSocketTask?
    private var client: URLSession?
    private var launch: Task<Void,Never>?, receiver: Task<Void,Never>?, sending: Task<Void,Never>?
    private var audio: AVAudioEngine?, player: AVAudioPlayerNode?, sample: AVAudioPlayer?
    private var capture:MicCapture?
    private var slot = UUID(), outputSlot = UUID(), waitingForClear = false, reconnecting = false
    private var queue = [Data](), queued = 0, pendingBytes = 0, ready = false, diagnostic = false
    private var fallbackAudio = false, micResumeTime: TimeInterval = 0
    private var localAudioCheck = false, audioCheckSamples = 0
    private var turn = 0
    private var ending: (turn:Int,bytes:Int,text:String)?
    private let outputFormat = AVAudioFormat(commonFormat:.pcmFormatFloat32,sampleRate:24000,channels:1,interleaved:false)!

    init() { UserDefaults.standard.set(sessionID,forKey:"TigerSession") }
    func begin(checkOnly: Bool = false) {
        guard !running else { return }
        reference = nil; sample?.stop(); sample = nil
        muted = false; running = true; reconnecting = false; diagnostic = checkOnly
        state = "Connecting"; detail = warmMessage
        let id = UUID(); slot = id
        launch = Task { [weak self] in await self?.connect(id:id, checkOnly:checkOnly) }
    }
    func checkMacAudio() {
        guard !running else {return}
        guard AVCaptureDevice.authorizationStatus(for:.audio) == .authorized else {
            state="Microphone permission needed";detail="Click Begin conversation to allow microphone access first.";return
        }
        running=true;muted=false;localAudioCheck=true;audioCheckSamples=0
        let id=UUID();slot=id
        do {try startAudio(id);state="Testing Mac audio locally"}
        catch {
            stop(status:"Audio unavailable",note:"The MacBook audio engine could not start. No audio was sent.");return
        }
        launch=Task { [weak self] in
            try? await Task.sleep(nanoseconds:1_500_000_000)
            guard let self,self.slot==id else {return}
            let n=self.audioCheckSamples, safe=self.fallbackAudio
            self.stop(status:n>0 ? "Mac microphone verified" : "No microphone samples",
                note:n>0 ? "Received microphone samples on this Mac. Nothing was saved or sent. \(safe ? "Safe audio mode is available." : "Voice processing is available.")" : "The engine started but macOS did not deliver microphone samples.")
            audioLog.notice("Local input check: \(n,privacy:.public) buffers; safe audio: \(safe,privacy:.public)")
        }
    }
    func newSession() {
        guard !running else { return }
        sessionID = UUID().uuidString.lowercased()
        UserDefaults.standard.set(sessionID,forKey:"TigerSession")
        transcript.removeAll()
        detail = "New session. Previous sessions have not been erased."
    }
    func toggleMute() { muted.toggle(); level = 0; if muted { queue.removeAll() } }
    func audition(_ n:Int) {
        guard !running, let url=Bundle.main.url(forResource:String(format:"tiger-original-%02d",n),withExtension:"wav") else {return}
        sample?.stop()
        do { sample=try AVAudioPlayer(contentsOf:url); sample?.play();reference="Playing audition \(n) · unapproved" }
        catch { detail="That audition could not be played." }
    }
    private func connect(id:UUID,checkOnly:Bool) async {
        if !checkOnly {
            let authorization = AVCaptureDevice.authorizationStatus(for:.audio)
            let allowed: Bool
            if authorization == .notDetermined {
                detail = "Allow microphone access when macOS asks, then start speaking."
                allowed = await AVCaptureDevice.requestAccess(for:.audio)
            } else { allowed = authorization == .authorized }
            guard slot==id else {return}
            guard allowed else { stop(status:"Microphone blocked",note:"Enable Shard-God Tiger in System Settings → Privacy & Security → Microphone.");return }
        }
        guard let port=localPort() else { stop(status:"Disconnected",note:"Couldn’t reserve a local connection port.");return }
        let token=(UUID().uuidString+UUID().uuidString).lowercased().replacingOccurrences(of:"-",with:"")
        let p=Process(), input=Pipe()
        p.executableURL=URL(fileURLWithPath:"/usr/bin/ssh")
        let configuration = FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Application Support/Dex Vox/connection.plist")
        guard let bytes=try? Data(contentsOf:configuration),
              let map=(try? PropertyListSerialization.propertyList(from:bytes,format:nil)) as? [String:String],
              let host=map["SSHHostAlias"], host.range(of:"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$",options:.regularExpression) != nil,
              let path=map["RemoteProjectPath"], path.range(of:"^/[A-Za-z0-9._/ -]{1,250}$",options:.regularExpression) != nil else {
            stop(status:"Host not configured",note:"Add your SSH host and project path to the local Dex Vox connection file.")
            return
        }
        let remoteCommand="cd '\(path)' && exec .venv-mlx/bin/python macbook_client/launch.py native"
        p.arguments=["-T","-o","BatchMode=yes","-o","StrictHostKeyChecking=yes","-o","ExitOnForwardFailure=yes",
            "-o","ConnectTimeout=8","-o","ServerAliveInterval=8","-o","ServerAliveCountMax=2",
            "-L","127.0.0.1:\(port):127.0.0.1:17860",host,remoteCommand]
        let log = Pipe()
        log.fileHandleForReading.readabilityHandler = { handle in
            let data = handle.availableData
            if data.isEmpty { handle.readabilityHandler=nil;return }
            let message=String(decoding:data,as:UTF8.self)
            if message.contains("port 17860 is in use")||message.contains("port 11439 is in use") {
                Task { @MainActor [weak self] in if self?.slot==id {self?.detail="Big Mac’s isolated pilot is busy. Try again when that session ends."} }
            }
        }
        p.standardInput=input; p.standardOutput=log; p.standardError=log
        process=p;sshInput=input
        do { try p.run(); try input.fileHandleForWriting.write(contentsOf:Data((token+"\n").utf8)) }
        catch { if slot==id { stop(status:"Disconnected",note:"Could not start the configured SSH connection.") };return }
        let config=URLSessionConfiguration.ephemeral
        config.timeoutIntervalForRequest=1.5;config.requestCachePolicy = .reloadIgnoringLocalCacheData
        let local=URLSession(configuration:config);client=local
        var target:URL?
        for _ in 0..<270 {
            if slot != id || Task.isCancelled {return}
            if !p.isRunning {
                let reason=detail.contains("pilot is busy") ? detail : "Big Mac did not start the isolated pilot. Check that it is awake, then retry."
                stop(status:"Disconnected",note:reason);return
            }
            if let url=URL(string:"http://127.0.0.1:\(port)/health"),
               let (body,response)=try? await local.data(from:url), (response as? HTTPURLResponse)?.statusCode==200,
               let info=(try? JSONSerialization.jsonObject(with:body)) as? [String:Any],
               info["protocol"] as? String == protocolName, info["cloud"] as? Bool == false {
                target=URL(string:"ws://127.0.0.1:\(port)/voice?events=1");break
            }
            try? await Task.sleep(nanoseconds:450_000_000)
        }
        guard slot==id else {return}
        guard let url=target else { stop(status:"Disconnected",note:"Big Mac never reported that its local models were ready.");return }
        var req=URLRequest(url:url)
        req.setValue("http://127.0.0.1:17860",forHTTPHeaderField:"Origin")
        req.setValue(token,forHTTPHeaderField:"X-Tiger-Native")
        req.setValue(sessionID,forHTTPHeaderField:"X-Tiger-Session")
        let sock=local.webSocketTask(with:req)
        ws=sock;sock.resume()
        receiver=Task { [weak self] in
            do {
                while let self, self.slot==id, !Task.isCancelled {
                    let msg=try await sock.receive()
                    guard self.slot==id else {return}
                    switch msg {
                        case .string(let s):
                            if s=="ready" {
                                self.ready=true
                                if checkOnly { self.stop(status:"Connection verified",note:"Authenticated Big Mac voice connection passed. The microphone stayed off.");return }
                                do { try self.startAudio(id); self.state="Starting microphone" }
                                catch { self.stop(status:"Audio unavailable",note:"Could not start the separate Mac audio paths. Check the devices in System Settings → Sound.");return }
                            } else {self.control(s)}
                        case .data(let data): self.play(data)
                        @unknown default:break
                    }
                }
            } catch {
                guard let self,self.slot==id else {return}
                if self.reconnecting || checkOnly {
                    self.stop(status:"Disconnected",note:"The local voice connection ended. Press Begin to retry.")
                } else {
                    self.stop(status:"Reconnecting",note:"Connection ended. Your microphone is off.")
                    self.detail="Connection ended. Press Begin to reconnect and resume the same session."
                }
            }
        }
    }
    private func startAudio(_ id:UUID) throws {
        // The microphone and speaker use independent devices, never an aggregate duplex unit.
        let engine=AVAudioEngine(), speaker=AVAudioPlayerNode()
        let actual=engine.outputNode.outputFormat(forBus:0)
        guard actual.sampleRate>0, actual.channelCount>0 else {throw NSError(domain:"TigerSpeaker",code:1)}
        audio=engine;player=speaker
        engine.attach(speaker);engine.connect(speaker,to:engine.mainMixerNode,format:outputFormat)
        engine.prepare();try engine.start();speaker.play()
        fallbackAudio=true
        let mic=try MicCapture { [weak self] data, peak in
            Task { @MainActor in
                guard let self,self.slot==id,!self.muted else{return}
                self.level=peak
                if self.localAudioCheck {self.audioCheckSamples+=1;return}
                if self.state=="Starting microphone" {
                    self.state="Listening";audioLog.notice("Live input converted; independent speaker engine running")
                }
                if self.state=="Speaking" || ProcessInfo.processInfo.systemUptime<self.micResumeTime {return}
                self.enqueue(data)
            }
        }
        capture=mic
        detail=localAudioCheck ? "Checking microphone locally. No samples leave this Mac." : "Safe audio mode: wait for Tiger to finish, or use Interrupt to speak sooner."
        mic.start { [weak self] ok in
            Task { @MainActor in
                guard let self,self.slot==id else{return}
                if !ok {self.stop(status:"Microphone unavailable",note:"macOS did not start the selected microphone. Check System Settings → Sound → Input.")}
                else {audioLog.notice("Independent Mac input and output started")}
            }
        }
        if !localAudioCheck {
            Task { [weak self] in
                try? await Task.sleep(nanoseconds:4_000_000_000)
                guard let self,self.slot==id,self.state=="Starting microphone" else{return}
                self.stop(status:"No microphone samples",note:"macOS opened the microphone, but Tiger received no usable samples.")
            }
        }
    }
    private func enqueue(_ data:Data) {
        guard ready,let sock=ws, queue.count<45 else {return}
        queue.append(data)
        if sending != nil {return}
        let id=slot
        sending=Task { [weak self] in
            guard let self else {return}
            while self.slot==id, !self.queue.isEmpty {
                let sample=self.queue.removeFirst()
                do { try await sock.send(.data(sample)) } catch {break}
            }
            if self.slot==id {self.sending=nil}
        }
    }
    private func control(_ text:String) {
        if text=="clear" {
            resetAudio(); waitingForClear=false;state="Interrupted";return
        }
        guard let bytes=text.data(using:.utf8),
            let e=(try? JSONSerialization.jsonObject(with:bytes)) as? [String:Any],
            let s=e["state"] as? String,let incoming=e["turn"] as? Int else {return}
        if s=="thinking" {
            // If an older response still had playback pending, don't mark it delivered.
            if incoming != turn && queued>0 { resetAudio() }
            turn=incoming; state="Thinking"
            if let h=e["heard"] as? String,!h.isEmpty { add("You: "+h) }
        } else if s=="drained",incoming==turn,let count=e["bytes"] as? Int,
            let reply=e["text"] as? String {ending=(incoming,count,reply);finishIfDrained()}
    }
    private func add(_ line:String) { transcript.append(line);if transcript.count>24 {transcript.removeFirst()} }
    private func play(_ data:Data) {
        guard !waitingForClear, let speaker=player,!data.isEmpty,data.count%2==0,data.count<=64000 else{return}
        if queued>=120 { stop(status:"Audio overloaded",note:"The playback buffer filled; nothing was silently discarded.");return }
        let n=data.count/2
        guard let buf=AVAudioPCMBuffer(pcmFormat:outputFormat,frameCapacity:AVAudioFrameCount(n)),
              let out=buf.floatChannelData?[0] else {return}
        buf.frameLength=AVAudioFrameCount(n)
        data.withUnsafeBytes { a in
            let b=a.bindMemory(to:UInt8.self)
            for j in 0..<n {out[j]=Float(Int16(bitPattern:UInt16(b[j*2])|(UInt16(b[j*2+1])<<8)))/32768}
        }
        if fallbackAudio && state != "Speaking" {queue.removeAll()}
        state="Speaking";queued+=1;pendingBytes+=data.count
        let cookie=outputSlot
        speaker.scheduleBuffer(buf,completionCallbackType:.dataPlayedBack) { [weak self] _ in
            Task { @MainActor in
                guard let self,self.outputSlot==cookie else{return}
                self.queued=max(0,self.queued-1);self.finishIfDrained()
            }
        }
        if !speaker.isPlaying {speaker.play()}
    }
    private func finishIfDrained() {
        guard queued==0,let e=ending,e.bytes==pendingBytes,!waitingForClear else{return}
        ending=nil;pendingBytes=0
        if fallbackAudio {micResumeTime=ProcessInfo.processInfo.systemUptime+0.18}
        state="Listening";add("Tiger: "+e.text)
        if let sock=ws { Task { try? await sock.send(.string("{\"action\":\"ack\",\"turn\":\(e.turn),\"bytes\":\(e.bytes)}")) } }
    }
    func interrupt() {
        guard let sock=ws,ready else{return}
        waitingForClear=true;resetAudio();state="Interrupted"
        Task { try? await sock.send(.string("{\"action\":\"interrupt\"}")) }
    }
    private func resetAudio() {
        outputSlot=UUID();queued=0;pendingBytes=0;ending=nil
        if fallbackAudio {micResumeTime=ProcessInfo.processInfo.systemUptime+0.18}
        player?.stop(); if audio?.isRunning==true {player?.play()}
    }
    private func closeAudioGraph() {
        capture?.stop();capture=nil
        outputSlot=UUID();player?.stop();audio?.stop();audio=nil;player=nil
    }
    func stop(status:String="Disconnected",note:String="Your microphone is off.") {
        slot=UUID();ready=false
        launch?.cancel();receiver?.cancel();sending?.cancel();launch=nil;receiver=nil;sending=nil
        closeAudioGraph()
        localAudioCheck=false;audioCheckSamples=0;fallbackAudio=false;micResumeTime=0
        ws?.cancel(with:.normalClosure,reason:nil);ws=nil;client?.invalidateAndCancel();client=nil
        try? sshInput?.fileHandleForWriting.close();sshInput=nil
        let owned=process;process=nil
        if let owned,owned.isRunning { Task.detached {
            try? await Task.sleep(nanoseconds:2_000_000_000)
            if owned.isRunning {owned.terminate()}
        } }
        queue.removeAll();queued=0;pendingBytes=0;ending=nil;turn=0;waitingForClear=false
        running=false;muted=false;level=0;state=status;detail=note
    }
}

struct TigerWindow: View {
    @ObservedObject var model: Conversation
    @State private var extras=false
    var body: some View {
        VStack(alignment:.leading,spacing:20) {
            VStack(alignment:.leading,spacing:6) {
                Text("STAR SILK  /  PRIVATE LINE").font(.system(size:10,weight:.semibold,design:.monospaced)).tracking(2.4).foregroundStyle(Color(red:0.76,green:0.72,blue:0.89))
                Text("The Shard-God").font(.system(size:42,weight:.regular,design:.serif))
                Text("Tiger").font(.system(size:20,weight:.medium,design:.serif)).foregroundStyle(.secondary)
            }
            HStack(spacing:9) { Circle().fill(model.running ? Color.teal : Color.gray).frame(width:8,height:8); Text(model.state).bold();Spacer()
                if model.running { ProgressView(value:min(1,model.level*4)).frame(width:88).accessibilityLabel("Microphone level") }
            }
            Text(model.detail).foregroundStyle(.secondary).font(.callout).fixedSize(horizontal:false,vertical:true)
            HStack {
                Button(model.running ? "End conversation" : "Begin conversation") { if model.running {model.stop()} else {model.begin()} }.buttonStyle(.borderedProminent).tint(Color(red:0.44,green:0.38,blue:0.64)).keyboardShortcut(.defaultAction)
                if model.running {
                    Button(model.muted ? "Unmute" : "Mute") { model.toggleMute() }
                    Button("Interrupt") {model.interrupt()}.disabled(model.state != "Speaking" && model.state != "Thinking")
                }
            }
            Text(model.speakingVoice).font(.caption).foregroundStyle(.secondary)
            DisclosureGroup("Auditions, transcript and connection",isExpanded:$extras) {
                VStack(alignment:.leading,spacing:10) {
                    HStack { Button("Check Big Mac connection"){model.begin(checkOnly:true)};Button("New session"){model.newSession()} }.disabled(model.running)
                    Button("Check Mac microphone locally"){model.checkMacAudio()}.disabled(model.running)
                    if !model.transcript.isEmpty { ScrollView { Text(model.transcript.joined(separator:"\n\n")).font(.callout).textSelection(.enabled).frame(maxWidth:.infinity,alignment:.leading) }.frame(maxHeight:150) }
                }.padding(.vertical,8)
            }
            Spacer(minLength:0)
        }.padding(32).frame(minWidth:485,minHeight:355,alignment:.topLeading)
         .background(Color(red:0.07,green:0.071,blue:0.108)).preferredColorScheme(.dark)
    }
}
@main struct TigerApp: App {
    @StateObject private var model=Conversation()
    var body: some Scene {
        Window("Shard-God Tiger",id:"tiger") { TigerWindow(model:model).onDisappear{model.stop()} }
            .defaultSize(width:550,height:440)
    }
}
