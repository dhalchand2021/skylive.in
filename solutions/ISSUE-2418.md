# Issue #2418 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2418
- Status: **needs a platform**

## Verdict

On X11 Ubuntu 24.04, `--mode background --private gnome-calculator` sends
an empty `ax.elements` table: the planner gets 0 elements, falls back to
pixel clicks, and the client refuses them (`bad_command: ... acts on
elements only`), so the task stops on the first command. GTK3 apps work.

The reporter's libatspi probe isolates it: GTK4 exposes every button over
AT-SPI with correct *window* extents but *screen* extents of (0, 0) -
gnome-calculator 46.3 / GTK 4.14.5 / at-spi2-core 2.52.0 with
`toolkit-accessibility` true. The element table builds from the screen
coordinates, hence empty-or-zeroed positions.

A fix (window extents plus the window origin, or a fallback when screen
extents are all zero) changes how every Linux element table is built and
must be verified against real AT-SPI trees - GTK3, GTK4 and a
non-GNOME app - which needs a Linux desktop this environment does not
have. The reporter's tables and payload log are the reference for whoever
picks it up on a machine like theirs.

## Response draft

Great diagnosis: GTK4 reports screen extents as (0, 0) while window extents are right, so the element table builds empty and Background has nothing to press. The fix belongs in the Linux element collection (window extents plus window origin, with a zero-screen fallback) but has to be validated against real AT-SPI on GTK3 and GTK4 - marking needs-a-platform; your coordinate tables are exactly the fixture we would test against if you want to take the patch on an Ubuntu box.
