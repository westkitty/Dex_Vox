# Private canon checklist

Use this optional local tool to flag phrases in an already-written character reply. The literal checklist never sends text to an inference service or adds it to a live conversation. Keep your checklist and draft in a private, nonsynced folder outside the Git checkout.

From **Live Talk → Check a draft against canon rules**, open **Checklist format** for an example, paste your checklist and draft, then choose **Check draft**. Both fields are cleared when you close the review, switch characters, enter Focus mode, or leave the workspace. The browser version performs a literal check without a server request.

## Optional local CLI

Save this sample as a JSON checklist, replacing its invented rules with your own:
```json
{
  "version": 1,
  "rules": [
    {"kind": "require", "when": "launch signal", "phrases": ["east gate"]},
    {"kind": "avoid", "phrases": ["north gate"]},
    {"kind": "review", "phrases": ["promised", "before dawn"]}
  ]
}
```

From the repo, pass the checklist and a local draft to the checker:
```sh
chmod 600 "$HOME/.dex-vox-private/canon.json"
python3 scripts/dex_vox_canon.py --contract "$HOME/.dex-vox-private/canon.json" < "$HOME/.dex-vox-private/draft.txt"
```

Results contain only rule numbers, finding types, and match counts. Exit 0 means no literal flags, 1 means review needed, and 2 means an invalid input. `require` flags absent phrases, `avoid` flags present phrases, and `review` marks phrases for a reader. A rule with `when` applies only if that phrase is present. The checker ignores case and punctuation between words, but never infers meaning, negation, who is speaking, or whether an unflagged reply matches canon. Keep the approval decision with a person.

## Optional: flag possible concerns about meaning

The original checklist still works offline and only compares literal phrases. For a separate meaning check, enter a short draft (up to 850 characters), open **Optional: ask the private local model about meaning**, and enter up to six short, plain-language boundaries, one per line. The boundary should state what matters in the story, for example: “The caretaker must not open the chamber while the bell is ringing.” The text may also need to be shortened to fit the model's input limit.

Only **Ask the private local model** sends the draft and these boundaries over the app’s existing private paired-host connection. It uses the configured installed local chat model, without switching to another model, reaching a cloud model, recording audio, saving the material, or adding to conversation history. End other foreground activity first. If a model is unavailable or can't complete the check, the offline literal tool still works. Closing the review clears its fields and results in the browser; an already-sent check may finish on the host, and the app never retries it automatically.

A possible conflict or uncertainty is a prompt for you to reread that numbered boundary and the draft, not an automatic edit or approval. “No advisory flags” is not proof that the draft respects your canon. The model may miss a paraphrase, misread negation, or lack relevant context you didn't provide.
