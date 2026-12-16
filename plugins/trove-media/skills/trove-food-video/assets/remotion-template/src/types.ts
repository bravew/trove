export type TransitionKind = "none" | "fade" | "slide" | "wipe";

export interface TimelineMeta {
  title: string;
  subtitle?: string;
  series?: string;
  channelName?: string;
  channelLogo?: string;
  brandColor?: string;
  fps: number;
  masterAudio?: string;
}

export interface CropBox {
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface SplitStackSpec {
  top: CropBox;
  bottom: CropBox;
  dividerHeight?: number;
  dividerColor?: string;
  zoomEnd?: number;
}

export interface HeroPhotoSpec {
  badge?: string;
  accent?: string;
  zoomOriginY?: number;
  scaleStart?: number;
  scaleEnd?: number;
}

export interface TimelineClip {
  id: string;
  src: string;
  startFrom: number;
  duration: number;
  transitionIn?: TransitionKind;
  transitionDuration?: number;
  punchIn?: boolean;
  cropX?: number;
  cropXEnd?: number;
  splitStack?: SplitStackSpec;
  heroPhoto?: HeroPhotoSpec;
  muted?: boolean;
  volume?: number;
}

export interface TitleCardSpec {
  start: number;
  duration: number;
  series?: string;
  title: string;
  subtitle?: string;
}

export interface ChapterSpec {
  number: string;
  title: string;
  start: number;
  duration: number;
}

export interface IngredientSpec {
  amount: string;
  name: string;
  note?: string;
  start: number;
  duration: number;
}

export type AnnotationPosition =
  | "top-left"
  | "top-right"
  | "bottom-left"
  | "bottom-right";

export interface AnnotationSpec {
  tag?: string;
  text: string;
  start: number;
  duration: number;
  position?: AnnotationPosition;
}

export interface EndCardSpec {
  start: number;
  duration: number;
  headline: string;
  cta?: string;
  nextVideo?: string;
}

export interface FoodTimeline {
  meta: TimelineMeta;
  clips: TimelineClip[];
  titleCard?: TitleCardSpec;
  chapters?: ChapterSpec[];
  ingredients?: IngredientSpec[];
  annotations?: AnnotationSpec[];
  endCard?: EndCardSpec;
}
