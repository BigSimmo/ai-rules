# Rules proposals

Agents never change the shared rules directly. `rules-watch.py` saves an agent's edit to a shared rules block here
(one file per edit, with the diff and an edit id). It also keeps the agent's added lines in that agent's own notes and
restores the shared block. Proposals wait here for the weekly rules batch (plan Amendment 12), where Josh approves or
rejects each change. Waiting and submitted files are not tracked in git.

