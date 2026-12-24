import React from 'react';
import {Img, staticFile} from 'remotion';
import {photoView} from '../photo.ts';
import type {Pair, PhotoItem, Rect} from '../photo.ts';

const place = (rect: Rect): React.CSSProperties => ({
  position: 'absolute',
  left: rect.left,
  top: rect.top,
  width: rect.width,
  height: rect.height,
  maxWidth: 'none',
});

// A still with its move. `index` counts from the item's first frame.
export const Photo: React.FC<{file: string; photo: Pair; frame: Pair; item: PhotoItem; index: number; seen?: Pair}> = (props) => {
  const view = photoView(props.photo, props.frame, props.item, props.index, props.seen);
  const [left, top, right, bottom] = view.box;
  const src = staticFile(props.file);
  const blur = view.blur;
  return (
    <div style={{position: 'absolute', width: props.frame[0], height: props.frame[1], overflow: 'hidden'}}>
      <div
        style={{
          position: 'absolute',
          width: view.board[0],
          height: view.board[1],
          overflow: 'hidden',
          transformOrigin: '0 0',
          transform: `scale(${props.frame[0] / (right - left)}, ${props.frame[1] / (bottom - top)}) translate(${-left}px, ${-top}px)`,
        }}
      >
        {blur ? (
          // Enlarged a little, so the soft edge of the blur falls outside the board.
          <div style={{position: 'absolute', inset: 0, filter: `blur(${blur.sigma}px) brightness(${blur.brightness})`, transform: `scale(${1 + (6 * blur.sigma) / view.board[1]})`}}>
            <Img src={src} style={place(blur)} />
          </div>
        ) : null}
        <Img src={src} style={place(view.photo)} />
      </div>
    </div>
  );
};
