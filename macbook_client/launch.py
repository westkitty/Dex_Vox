"""Own only this local pilot's processes. No daemon, no changes to production."""
import contextlib, json, os, pathlib, re, select, signal, socket, subprocess, sys, time, urllib.request
BASE=pathlib.Path(__file__).resolve().parent.parent
LOCAL="http://127.0.0.1:"
def stop(p):
    if p is None or p.poll() is not None:return
    p.terminate()
    try:p.wait(timeout=5)
    except subprocess.TimeoutExpired:p.kill();p.wait(timeout=4)
def probe(url,p,seconds):
    end=time.monotonic()+seconds
    while time.monotonic()<end:
        if p.poll() is not None: raise RuntimeError(f"Owned local process exited ({p.returncode})")
        try:
            with urllib.request.urlopen(url,timeout=1) as r:return json.load(r)
        except (OSError,ValueError):time.sleep(.25)
    raise RuntimeError("Local model startup timed out")
def free(port):
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
        try:s.bind(("127.0.0.1",port))
        except OSError:raise RuntimeError(f"Big Mac port {port} is in use; no process was stopped") from None
def main():
    os.umask(0o077); os.chdir(BASE)
    if sys.argv[1:] != ["native"]:raise SystemExit("This snapshot ships the native client only.")
    token=sys.stdin.readline().strip()
    if not re.fullmatch(r"[0-9a-f]{64}",token):raise SystemExit("Native session handshake missing")
    free(17860);free(11439)
    run=BASE/".local"/"logs"/str(time.time_ns());run.mkdir(parents=True)
    print(f"Evidence: {run}",flush=True)
    env=os.environ.copy()
    env.update(PYTHONPATH=str(BASE),OLLAMA_HOST="127.0.0.1:11439",OLLAMA_MODELS=str(BASE/"models/ollama"),
        OLLAMA_CONTEXT_LENGTH="2048",OLLAMA_KEEP_ALIVE="10m",OLLAMA_NO_CLOUD="1",HF_HUB_OFFLINE="1",TRANSFORMERS_OFFLINE="1",
        HF_HOME=str(BASE/"models/huggingface"),HF_HUB_DISABLE_TELEMETRY="1",HF_HUB_DISABLE_IMPLICIT_TOKEN="1",
        NO_PROXY="127.0.0.1,localhost",PYTHONUNBUFFERED="1",TIGER_NATIVE_TOKEN=token)
    server=BASE/"macbook_client"/"server.py"
    py=BASE/".venv-mlx/bin/python"
    oll=web=None
    def shutdown(*_):raise KeyboardInterrupt
    signal.signal(signal.SIGTERM,shutdown);signal.signal(signal.SIGHUP,shutdown)
    try:
        with (run/"ollama.log").open("x") as ol,(run/"server.log").open("x") as wl:
            oll=subprocess.Popen(["/opt/homebrew/bin/ollama","serve"],env=env,stdout=ol,stderr=ol,stdin=subprocess.DEVNULL)
            probe(LOCAL+"11439/api/version",oll,10)
            req=urllib.request.Request(LOCAL+"11439/api/chat",data=json.dumps({"model":"qwen2.5:3b","messages":[{"role":"user","content":"Say ready."}],"stream":False,"options":{"num_predict":8,"num_ctx":2048}}).encode(),headers={"Content-Type":"application/json"})
            with urllib.request.urlopen(req,timeout=28) as r:
                if not json.load(r).get("message",{}).get("content"):raise RuntimeError("Ollama did not generate locally")
            web=subprocess.Popen([str(py),str(server)],env=env,stdout=wl,stderr=wl,stdin=subprocess.DEVNULL)
            state=probe(LOCAL+"17860/health",web,120);print("Ready:",state,flush=True)
            while oll.poll() is None and web.poll() is None:
                if select.select([sys.stdin],[],[],.4)[0] and not sys.stdin.readline():return
            raise RuntimeError("A local engine stopped; see the session diagnostic")
    except KeyboardInterrupt:pass
    finally:
        stop(web);stop(oll)
if __name__=="__main__":main()
