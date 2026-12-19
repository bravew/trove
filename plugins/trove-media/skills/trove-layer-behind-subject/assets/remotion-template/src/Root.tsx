import {Composition, type CalculateMetadataFunction} from 'remotion';
import {MiddleLayer, type Props} from './MiddleLayer';

const defaults: Props = {
  schemaVersion: 2,
  canvas: {width: 1920, height: 1080, fpsNum: 30, fpsDen: 1},
  window: {startFrame: 0, windowFrames: 1},
  middle: {kind: 'text', text: 'Title', animation: 'none', x: 960, y: 540, scale: 1, rotation: 0},
};

const metadata: CalculateMetadataFunction<Props> = ({props}) => {
  const {width, height, fpsNum, fpsDen} = props.canvas;
  if (props.schemaVersion !== 2) throw new Error('Unsupported layer props');
  return {width, height, fps: fpsNum / fpsDen, durationInFrames: props.window.windowFrames};
};

export function Root() {
  return <Composition id="MiddleLayer" component={MiddleLayer} defaultProps={defaults} calculateMetadata={metadata} />;
}
