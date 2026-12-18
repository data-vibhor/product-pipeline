Pin the CI runners in .github/workflows/ci.yml to Ubuntu 24.04.

GitHub moved `ubuntu-latest` to Ubuntu 26.04, and the browser job now fails at "Install the browser" with:
"ERROR: Playwright does not support chromium on ubuntu26.04-x64". Because the browser job fails, the deploy job is skipped.

Change every `runs-on: ubuntu-latest` in .github/workflows/ci.yml to `runs-on: ubuntu-24.04` (five jobs: lint, test, browser, image, deploy). Change nothing else in that file or anywhere else.

This is a CI configuration change with no change in app behaviour, so no new test is needed. Do not change any app code.
