# [R50] "Lesson:" -> Skill graduation (rules-batch note)

Today a line starting `Lesson:` goes to Crosswalk `lessons` (global rule: "On 'Lesson:'..."). Nothing ever turns a repeated
lesson into a skill, so the same correction recurs. Graduation closes that loop without any new always-on mechanism.

**Rule of thumb (applied in the weekly `rules-batch` run, not in a hook):**
1. `rules-batch.py` lists Crosswalk `lessons` from the last 7 days, grouped by subject.
2. A subject with **3 or more** lessons, or one lesson repeated after it was "fixed", is a graduation candidate.
3. The batch drafts (never installs) a `skills/<name>/SKILL.md` stub: trigger sentence, the 3-7 steps the lessons imply,
   and the exact Josh wording quoted (no patient or work-mail text).
4. Josh or a reviewing agent approves; the normal skill install route (`skill_install.py`) delivers it. The lessons that
   were graduated get a `graduated: <skill>` note so they are not listed again.

**Not included, by design:** no new hook, no auto-install, no write outside `drafts/`. `core.md` is unchanged (5,500/5,500).
**Hook note:** nothing needs hooking; the existing `rules-batch` schedule is the only trigger.
