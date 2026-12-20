# Issue #2275 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2275
- Status: **needs a platform**

## Verdict

Swift/launch issue: BrainLaunch.ownerTokenEnv
(app/Sources/FreefallCore/BrainLaunch.swift:114) says the brain removes the
owner token from its environment at start, and the brain does
(server/__init__.py:61 os.environ.pop(OWNER_TOKEN_ENV)), but on
posix_spawn-style launches the parent's copy in the app's environment block
stays readable by other processes of the same user until the app exits.

The brain-side pop is already correct; the remaining work is in the macOS
app's process launch (pass the token via a pipe or a short-lived file
descriptor instead of the environment), which needs the Swift toolchain.

## Response draft

Needs the macOS client - the Python side already pops the token (#958); the app should stop putting it in the environment block in the first place.
