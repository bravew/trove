import React from 'react';
import {Clip} from './Clip';

// A rendered map journey. Its own component, so labels or effects can go here.
export const MapClip: React.FC<{file: string; from: number}> = (props) => <Clip {...props} />;
