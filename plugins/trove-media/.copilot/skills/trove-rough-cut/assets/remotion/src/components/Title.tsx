import React from 'react';
import type {Pair} from '../photo.ts';

// The same places and sizes as draw_title in picture.py, drawn with the browser's fonts.
const FAMILY = "'Helvetica Neue', 'Segoe UI', 'Hiragino Sans GB', 'Microsoft YaHei', 'Apple SD Gothic Neo', 'DejaVu Sans', 'Noto Sans CJK SC', sans-serif";

const layout = (text: string, [width, height]: Pair, over: boolean) => {
  const context = document.createElement('canvas').getContext('2d')!;
  let points = Math.round(Math.min(width, height) * (over ? 0.06 : 0.085));
  for (;;) {
    context.font = `${points}px ${FAMILY}`;
    const length = (line: string) => context.measureText(line).width;
    // Chinese and Japanese have no spaces, so those texts wrap by character.
    const spaced = text.includes(' ') || /^[\x00-\x7f]*$/.test(text);
    const lines: string[] = [];
    for (const part of spaced ? text.split(/\s+/).filter(Boolean) : Array.from(text)) {
      const last = lines[lines.length - 1];
      const trial = last === undefined ? part : spaced ? `${last} ${part}` : last + part;
      if (last !== undefined && length(trial) <= width * 0.8) lines[lines.length - 1] = trial;
      else lines.push(part);
    }
    const step = Math.round(points * 1.3);
    if (points <= 12 || (step * lines.length <= height * 0.7 && Math.max(...lines.map(length)) <= width * 0.9)) {
      const top = over ? Math.round(height * 0.88) - step * lines.length : Math.floor((height - step * lines.length) / 2);
      return {points, step, lines, top, ascent: context.measureText('Hg').fontBoundingBoxAscent};
    }
    points = Math.round(points * 0.9);
  }
};

// `over`: low on the picture with a soft shadow. Otherwise a card of its own.
// The text is a React child, so it is shown as text, whatever it contains.
export const Title: React.FC<{text: string; frame: Pair; over: boolean}> = ({text: written, frame, over}) => {
  const text = written.replaceAll(' // ', ' · ');
  const {points, step, lines, top, ascent} = layout(text, frame, over);
  const id = React.useId();
  const words = lines.map((line, index) => (
    <text key={index} x={frame[0] / 2} y={top + index * step + ascent} textAnchor="middle">
      {line}
    </text>
  ));
  return (
    <svg width={frame[0]} height={frame[1]} style={{position: 'absolute', background: over ? undefined : 'rgb(12,12,14)', fontFamily: FAMILY, fontSize: points}}>
      {over ? (
        <>
          <filter id={id} x="0" y="0" width={frame[0]} height={frame[1]} filterUnits="userSpaceOnUse">
            <feGaussianBlur stdDeviation={points / 14} />
          </filter>
          <g filter={`url(#${id})`} fill="black" stroke="black" strokeWidth={2 * Math.max(1, Math.floor(points / 16))} opacity={220 / 255}>
            {words}
          </g>
        </>
      ) : null}
      <g fill="rgb(245,245,245)">{words}</g>
    </svg>
  );
};
