# Private canon checklist

Use this optional local tool to flag phrases in an already-written character reply. Nothing is wired into a live conversation or submitted to an inference service. Keep your checklist and draft in a private, nonsynced folder outside the Git checkout.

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
