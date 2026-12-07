/* Mono capture and resampling to 16 kHz. No mic audio is sent by this worklet. */
class VoxCapture extends AudioWorkletProcessor {
  constructor(){super();this.phase=0;this.sum=0;this.n=0;this.buffer=new Int16Array(320);this.i=0;}
  process(inputs){
    const a=inputs[0]?.[0];if(!a)return true;
    for(let i=0;i<a.length;i++){
      this.sum+=a[i];this.n++;this.phase+=16000;
      if(this.phase>=sampleRate){
        this.phase-=sampleRate;
        this.buffer[this.i++]=Math.max(-32768,Math.min(32767,Math.round((this.sum/this.n)*32768)));
        this.sum=0;this.n=0;
        if(this.i===320){this.port.postMessage(this.buffer,[this.buffer.buffer]);this.buffer=new Int16Array(320);this.i=0;}
      }
    }return true;
  }
}
registerProcessor("vox-capture",VoxCapture);
