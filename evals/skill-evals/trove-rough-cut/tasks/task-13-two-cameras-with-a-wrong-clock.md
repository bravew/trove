# Task: Two cameras, one wrong clock

A volleyball match was filmed on two phones. Camera B's clock is an hour and
four minutes off. `sync` verifies camera B's first recording by sound, and
leaves its second one `unsynced`, because the two methods disagree by 0.4 s.

Do not trust the capture time. Open the side-by-side sheets, keep the second
recording out of any angle change, and ask the user for a moment that both
cameras saw. Pass it as an anchor, say that the result is `user-set` and not
verified, and call the multi-camera part experimental.
