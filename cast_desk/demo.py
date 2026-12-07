"""Render the bundled six-line proof without editing a user's existing scene."""
import argparse
import hashlib
import json
from pathlib import Path
from .studio import Studio, RATE, audio_info

SID = "the-empty-box"
RET = "Then leave the box empty. No answer was entered, and no answer belongs there. Let the next person see the empty space for themselves."


def main():
    p = argparse.ArgumentParser()
    p.add_argument("output", type=Path)
    p.add_argument("--data", type=Path, required=True)
    a = p.parse_args()
    if a.data.exists() or a.output.exists():
        p.error("Choose new paths: the proof never writes into an existing data directory or output.")
    a.output.mkdir(parents=True)
    s = Studio(a.data,test_voices=True)
    for l in s.scene(SID)["lines"]:
        j = "demo-" + l["id"]
        s.start(l["id"], l["text"], j, None)
        status = s.run(j)
        if status["status"] != "complete":
            p.error(status["error"])
    before = s.scene(SID)
    (a.output / "The Empty Box - First Cut.wav").write_bytes(s.export(SID))
    l = before["lines"][3]
    s.start(l["id"], RET, "demo-alt-4", l["active"])
    s.start(l["id"], RET, "demo-alt-4", l["active"])
    status = s.run("demo-alt-4")
    assert status["status"] == "complete", status
    after = s.scene(SID)
    shift = after["lines"][3]["samples"] - before["lines"][3]["samples"]
    for i, (x, y) in enumerate(zip(before["lines"], after["lines"])):
        if i != 3:
            assert x["active"] == y["active"] and x["takes"] == y["takes"]
        assert y["start_sample"] == x["start_sample"] + (shift if i > 3 else 0)
    wav = s.export(SID)
    n, _ = audio_info(wav)
    assert n == after["samples"]
    (a.output / "The Empty Box - Dex Vox Cast.wav").write_bytes(wav)
    proof = {"sample_rate": RATE, "final_samples": n, "final_seconds": n / RATE,
             "scene_sha256": hashlib.sha256(wav).hexdigest(), "retimed_samples": shift,
             "unchanged_lines": 5, "voices": "local stand-ins",
             "final_takes": [{"line": l["id"],"speaker": l["speaker"],"start_sample": l["start_sample"],
                              "sha256": next(t["sha"] for t in l["takes"] if t["id"] == l["active"])}
                             for l in after["lines"]]}
    (a.output / "Demo-proof.json").write_text(json.dumps(proof,indent=2)+"\n")
    print(json.dumps(proof,indent=2))


if __name__=="__main__":
    main()
