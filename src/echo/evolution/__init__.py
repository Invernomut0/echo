"""How ECHO changes itself: it finds a weak point, tries a change on a copy, keeps what helps.

``agenda``   what is worth improving, from evidence it did not make up
``params``   the settings it may tune, with bounds
``fitness``  the trial: same conversations, before and after, with cases it never sees
``engine``   the loop, the decisions, the watch after a promotion and the rollback
``charter``  its values, which it can revise slowly

Changes to source code are written by ``echo.self_modification`` and put in place, or taken
back, by ``scripts/echo_guard.py``, a separate process that survives a broken version.
"""
