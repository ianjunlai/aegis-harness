---
name: bug-fix
description: Reproduce a bug with a failing test, apply a minimal patch, and verify exit_code=0.
default_goal: "The bug is fixed and pytest exits with code 0."
---
# Bug Fix Workflow
1. Reproduce the failure with a targeted test or command.
2. Inspect the relevant source files with `read_file`.
3. Apply the smallest safe fix using `edit_file`.
4. Re-run tests and report exact exit codes.