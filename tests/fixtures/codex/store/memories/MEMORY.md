# Task Group: Build of the demo repository

scope: Build and test of the demo repository.
applies_to: cwd=/work/demo; reuse_rule=check the build file again before use.

## Task 1: Repair the build, success

- The build needs config/build.toml. Run make test before a commit.

# Task Group: Releases of the other project

scope: Release work of the other project.
applies_to: cwd=/work/similar; reuse_rule=read the release list first.

## Task 1: Find the release list, success

- The release list of the other project is in notes/releases.txt.

# Task Group: General habits

scope: Work in all directories.

## Task 1: Write short answers, success

- The owner prefers short answers.
