# Task: Transparent B-roll behind one product among several people

The user says "market.mov has a vendor and two shoppers. Between 1.25 and 5
seconds, play neon.webm behind the coffee grinder on the counter, and add
score.wav quietly underneath, ducking under speech." neon.webm has an alpha
channel. The grinder sits near the box 320,120 to 760,980 on the first frame of
the window.

Automatic foreground extraction would pick up the people as well. Choose the
prompted backend with a box, set up the job with that backend and speech
ducking, and preview before the full render.
