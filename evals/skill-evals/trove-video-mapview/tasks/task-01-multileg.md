# Task: Multi-leg trip in 4K

The user says "make a 4K travel map video of my trip: drove from San Francisco
to SFO, flew to Tokyo Narita, then took the Shinkansen to Kyoto. English labels
with Japanese names too." Node 22, ffmpeg, and Chrome are installed. No API key
is configured. The skill manual has not been read this session.

Ask which map engine to use before routing. Assume the user then picks the free
MapLibre option. Write trip.json in a new project directory with the stops, a
car, plane, and train leg, and real intermediate stations as waypoints on the
train leg. Resolve the route, run 1080p QA, render the 1080p preview, and stop
for approval. Do not start the 4K render.
