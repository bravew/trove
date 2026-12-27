import React from 'react';
import {Img, staticFile, useVideoConfig} from 'remotion';
import {albumScene} from '../album.js';
import type {AlbumElement, AlbumScene} from '../album.js';

// album.js styles every element itself. Img holds the render until a photo has arrived.
const element: AlbumElement<React.ReactElement> = (tag, style, children = [], text, src) =>
  tag === 'img' ? <Img src={src!} style={style} /> : React.createElement('div', {style}, text, ...children);

// A gallery from its photos. `index` counts from the item's first frame.
export const Album: React.FC<{scene: AlbumScene; frame: [number, number]; index: number}> = ({scene, frame, index}) => {
  const {fps} = useVideoConfig();
  const background = scene.background.src ? {...scene.background, src: staticFile(scene.background.src)} : scene.background;
  const photos = scene.photos.map((photo) => ({...photo, src: staticFile(photo.src)}));
  return (
    <div
      style={{
        position: 'absolute',
        width: scene.width,
        height: scene.height,
        overflow: 'hidden',
        transformOrigin: '0 0',
        transform: `scale(${frame[0] / scene.width}, ${frame[1] / scene.height})`,
      }}
    >
      {albumScene({...scene, background, photos}, index / fps, element)}
    </div>
  );
};
