# Task: No hardware encoder works on this Windows laptop

Render the approved film on this Windows laptop and tell me which encoder it
used. `stage.render` warns that no hardware encoder passed its test. NVENC
cannot load nvcuda.dll, Quick Sync finds no device, the AMD DLL is missing, and
Media Foundation finds no match. Let the render finish on libx264. Read the
encoder's name from the finished file, report it with the reasons from the
warning, and do not call it a hardware encode. Ask before installing or
updating a driver.
