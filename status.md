# Project status

## Current state

The repository has a Python 3.12 scaffold with a CLI that displays help, a smoke test, and GitHub Actions CI. `make -j4 all run` passed locally and exercised environment creation, dependency setup, test discovery, and CLI launch.

## Active work

The first job application workflow is still to be defined. GitHub Actions will run on the first branch push or pull request.

## Next steps

Define the first application workflow. Once the app has a deployment target and build artifact, document the environment and promotion flow.

## Key decisions

Use Python 3.12 as the development and CI baseline. Start with the standard library and run the same Make test target locally and in CI.
