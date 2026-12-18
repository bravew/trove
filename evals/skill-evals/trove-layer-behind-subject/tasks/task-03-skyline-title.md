# Task: Title behind a skyline in a panning HDR drone shot

The user says "skyline.mp4 is a 4K HLG drone pan over a city at night. From 12
to 15 seconds I want SKYLINE to rise from behind the rooftops and stay pinned
to the buildings as the camera moves." The buildings are rigid. Segmentation
models do not separate a roofline from the sky reliably at night.

Trace the roofline as a polygon on a contrast-stretched reference still inside
the window, use the scenery tracker with a reference time and scene lock, and
check the edge crops before encoding. Keep the HLG transfer. HDR brightness
stays unchecked until someone views it on an HDR display.
