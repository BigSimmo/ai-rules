# Rules proposals

`rules-watch.py` saves an agent's edit to a shared rules block here (one file per edit, with the diff). It also keeps
the agent's added lines in that agent's own notes and restores the shared block. Once a week,
`rules-proposals-weekly.ps1` opens one pull request with the waiting proposals for review and sends Josh one digest line.
Good proposals are promoted by editing `global-rules.md` in that PR. Waiting and submitted files are not tracked here.
