# What counts as a valid finding

This rubric is the contract between the reviewer and the people who label the
dataset. It applies to every reviewer measured here, naqid or otherwise.

## A finding is valid when

1. **It is true.** The code really behaves the way the finding says. A guess
   ("this might be null") without a path that makes it happen is not a finding.
2. **It belongs to the change.** The defect is introduced or exposed by a line
   the diff adds, changes or removes. Problems in untouched code are out of scope.
3. **It is located.** It names the file and the line (or the function) so a
   developer can go straight to it.
4. **It states the impact.** What goes wrong for the user, the data or the
   system if this ships.

## A finding is not valid when

- It is a formatting, naming or style preference.
- It asks for comments, docs or tests without a defect behind the request.
- It is advice that starts with "consider" and has no concrete failure.
- It repeats another finding. The same defect reported twice counts once.

## Empty is a real answer

A sound change gets an empty list. A reviewer that invents a comment on a
clean change has produced a false alarm, and false alarms are measured.

## Severity

Severity describes impact, not how clever the catch was. See `severity.toml`.

| Severity | Meaning |
|---|---|
| high | Clearly breaks a business outcome, security, or data integrity |
| medium | Limited functional impact |
| low | A maintainability improvement backed by evidence |

A personal preference is not a low-severity defect. It is not a defect.

## Labelling rules

- Every case is labelled by a person. A model never edits the gold answers.
- A case with no expected findings must have been read by a person who
  concluded it is clean. "Nobody commented on the PR" is not evidence.
- A historical review comment is not automatically correct. Verify it.
- Ambiguous cases are discussed and resolved by people, then recorded.
- A legitimate secondary observation that a careful reviewer could reasonably
  raise is recorded as `optional`: it is neither rewarded nor punished.

## How matching works

See `src/naqid/evals/matcher.py`. In short: same file, same place (within a
few lines of the labelled anchor, or quoting it), same subject (one of the
labelled keyword patterns appears in the finding). Findings that land on the
right line but argue something else are listed in the report as near misses so
a person can check whether the label or the reviewer was wrong.
