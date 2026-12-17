# Hypothesis drafts

`python -m qlab new <id>` writes `<id>.yaml` here. Drafts are editable until you seal them:
`python -m qlab show <id>` prints the spec and a confirmation token, and
`python -m qlab seal <id> --confirm <token>` (or `qlab run <id> --confirm <token>`) seals exactly that
spec. After that the sealed copy in `sealed/` is what counts.
