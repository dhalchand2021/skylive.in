# Upstream #142: Queue several requests and run them one after another

https://github.com/walidboulanouar/freefall/issues/142 · Status: **partial on main**

---

**Evidence:** The session already serialises work: one acting turn at a time (`live_turn`, acting lock `safety/acting.py`), and typed requests while busy are refused with `busy: another action is running`. What is missing is an explicit FIFO **queue** UI/protocol (`queue` only appears in incidental code).

**Follow-up:** add `task.queue` event + popover list; run them through `Session.start` in order. Moderate size.
