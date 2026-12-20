# Issue #2393 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2393
- Status: **needs a platform**

## Verdict

Windows install experience: no stated system requirements or
prerequisites, SmartScreen/security warnings during setup, a slow install,
and thin installation/troubleshooting docs. The asks are all Windows-side:
the MSI's install time and contents, which warnings SmartScreen shows for
the current signing state, and the true minimum spec (OS build, disk,
VC runtime) - each of which has to be measured on a Windows machine to be
written down honestly. This environment has no Windows host, so none of it
can be timed or observed here.

Follow-up once a Windows machine is available: a requirements and
"Windows protected your PC" walkthrough section in the docs, plus whatever
the timing shows (payload size, per-file AV scanning).

## Response draft

All four points are Windows-side and need a real Windows machine to answer honestly: measured install time, the exact SmartScreen text for our current signing, and the verified minimum spec. We will start with a requirements and security-warning walkthrough in the docs as soon as one is available - if you can note your Windows build and how long the MSI took end to end, that becomes the first data point.
