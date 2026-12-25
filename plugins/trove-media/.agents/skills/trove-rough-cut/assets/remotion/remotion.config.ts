import {Config} from '@remotion/cli/config';

// PNG frames and BT.709 keep colours close to the ffmpeg preview.
Config.setVideoImageFormat('png');
Config.setColorSpace('bt709');
