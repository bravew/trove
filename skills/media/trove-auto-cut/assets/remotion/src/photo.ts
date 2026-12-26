// Photo layout and moves, ported from picture.py. A test compares the two.

export type Pair = [number, number];
export type Rect = {left: number; top: number; width: number; height: number};

export const FILL_SHARE = 0.72; // a photo keeps at least this share of itself when it fills the frame
export const MOVE_ZOOM = 1.12;
export const FOCUS_ZOOM = 1.3;

// Python rounds halves to even.
const round = (x: number) => (Math.abs((x % 1) - 0.5) < 1e-9 ? 2 * Math.round(x / 2) : Math.round(x));
const clamp = (x: number, low: number, high: number) => Math.min(high, Math.max(low, x));

export const fillsFrame = (photo: Pair, size: Pair): boolean => {
  const a = photo[0] / photo[1];
  const b = size[0] / size[1];
  return Math.min(a, b) / Math.max(a, b) >= FILL_SHARE;
};

// [start, length] of the filled crop on each axis, as shares of the photo.
const fillWindow = (photo: Pair, size: Pair, focus?: Pair | null): Pair[] => {
  const ratio = size[0] / size[1] / (photo[0] / photo[1]);
  const at = focus ?? [0.5, 0.5];
  return [Math.min(1, ratio), Math.min(1, 1 / ratio)].map(
    (share, axis) => [clamp(at[axis]! - share / 2, 0, 1 - share), share] as Pair,
  );
};

export const boardPoint = (photo: Pair, size: Pair, focus: Pair, margin = 1, inset = 1): Pair => {
  if (fillsFrame(photo, size)) {
    const window = fillWindow(photo, size, focus);
    return focus.map((at, i) => clamp((at - window[i]![0]) / window[i]![1], 0, 1)) as Pair;
  }
  const scale = Math.min((size[0] * inset) / photo[0], (size[1] * inset) / photo[1]);
  return focus.map((at, i) => 0.5 + ((at - 0.5) * photo[i]! * scale) / (size[i]! * margin)) as Pair;
};

export const focusZoom = (photo: Pair, size: Pair, focus: Pair): number => {
  const [x, y] = boardPoint(photo, size, focus);
  const needed = fillsFrame(photo, size)
    ? Math.max(...[x, y].map((at) => 0.5 / Math.max(1e-6, Math.min(at, 1 - at))))
    : 1 + 2 * Math.max(Math.abs(x - 0.5), Math.abs(y - 0.5));
  return Math.min(FOCUS_ZOOM, Math.max(MOVE_ZOOM, needed));
};

// The part of the board in view, as [left, top, right, bottom].
export const moveBox = (
  move: string,
  progress: number,
  board: Pair,
  point: Pair | null = null,
  zoom = MOVE_ZOOM,
  glide = false,
): [number, number, number, number] => {
  let eased = progress * progress * (3 - 2 * progress);
  if (glide) eased = 0.7 * progress + 0.3 * eased;
  const full = zoom;
  let x = 0.5;
  let y = 0.5;
  const low = 0.5 / full;
  const high = 1 - 0.5 / full;
  const target = (point ?? [0.5, 0.5]).map((at) => clamp(at, low, high)) as Pair;
  if (move === 'push-in' || move === 'push-out') {
    const share = move === 'push-in' ? eased : 1 - eased;
    zoom = 1 + (full - 1) * share;
    [x, y] = target.map((at) => 0.5 + (at - 0.5) * share) as Pair;
  } else if (move === 'pan-left' || move === 'pan-right') {
    const start = move === 'pan-right' ? low : high;
    const end = point ? target[0] : 1 - start;
    [x, y] = [start + (end - start) * eased, target[1]];
  } else if (move === 'pan-up' || move === 'pan-down') {
    const start = move === 'pan-down' ? low : high;
    const end = point ? target[1] : 1 - start;
    [x, y] = [target[0], start + (end - start) * eased];
  } else {
    zoom = 1;
  }
  const width = board[0] / zoom;
  const height = board[1] / zoom;
  const left = board[0] * x - width / 2;
  const top = board[1] * y - height / 2;
  return [Math.max(0, left), Math.max(0, top), Math.min(board[0], left + width), Math.min(board[1], top + height)];
};

// Where the whole photo sits so that it covers the board, cropped around `centering`.
const cover = (photo: Pair, board: Pair, centering: Pair): Rect => {
  const wider = photo[0] / photo[1] >= board[0] / board[1];
  const crop: Pair = wider ? [(board[0] / board[1]) * photo[1], photo[1]] : [photo[0], photo[0] / (board[0] / board[1])];
  const scale: Pair = [board[0] / crop[0], board[1] / crop[1]];
  return {
    left: -(photo[0] - crop[0]) * centering[0] * scale[0],
    top: -(photo[1] - crop[1]) * centering[1] * scale[1],
    width: photo[0] * scale[0],
    height: photo[1] * scale[1],
  };
};

export type Board = {
  board: Pair;
  photo: Rect; // the sharp photo on the board
  blur: (Rect & {sigma: number; brightness: number}) | null; // behind a photo of another shape
};

export const photoBoard = (photo: Pair, size: Pair, margin = 1, focus: Pair | null = null, inset = 1): Board => {
  const board: Pair = [2 * round((size[0] * margin) / 2), 2 * round((size[1] * margin) / 2)];
  if (fillsFrame(photo, size)) {
    const centering = fillWindow(photo, size, focus).map(([start, share]) => (share < 1 ? start / (1 - share) : 0.5));
    return {board, photo: cover(photo, board, centering as Pair), blur: null};
  }
  const box: Pair = [round(size[0] * inset), round(size[1] * inset)];
  let [width, height] = box;
  if (photo[0] / photo[1] > box[0] / box[1]) height = round((photo[1] / photo[0]) * box[0]);
  else if (photo[0] / photo[1] < box[0] / box[1]) width = round((photo[0] / photo[1]) * box[1]);
  const small = Math.max(2, Math.floor(board[0] / 8));
  return {
    board,
    photo: {left: Math.floor((board[0] - width) / 2), top: Math.floor((board[1] - height) / 2), width, height},
    blur: {...cover(photo, board, [0.5, 0.5]), sigma: (Math.max(2, Math.floor(board[1] / 200)) * board[0]) / small, brightness: 0.6},
  };
};

export type PhotoItem = {move?: string; focus?: Pair | null; frames: number};

// The board and the part of it in view on frame `index` of a photo item.
// `seen` is how long a transition shows the photo before and after its own range.
export const photoView = (photo: Pair, size: Pair, item: PhotoItem, index: number, seen: Pair = [0, 0]) => {
  const move = item.move || 'none';
  const focus = item.focus ?? null;
  if (move === 'none') {
    const board = photoBoard(photo, size, 1, focus);
    return {...board, box: [0, 0, board.board[0], board.board[1]] as [number, number, number, number]};
  }
  const zoom = focus ? focusZoom(photo, size, focus) : MOVE_ZOOM;
  // A pan slides the view, so a whole photo needs a border to slide into.
  const inset = move.startsWith('pan') ? 2 - zoom : 1;
  const board = photoBoard(photo, size, zoom, focus, inset);
  const point = focus ? boardPoint(photo, size, focus, zoom, inset) : null;
  const [head, tail] = seen;
  const last = Math.max(1, item.frames + head + tail - 1);
  const progress = clamp((index + head) / last, 0, 1);
  return {...board, box: moveBox(move, progress, board.board, point, zoom, head > 0 || tail > 0)};
};
