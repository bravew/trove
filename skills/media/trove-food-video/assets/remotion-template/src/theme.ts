export const PALETTE = {
  cream: "#FAF5EC",
  espresso: "#1F1A17",
  terracotta: "#C8553D",
  sage: "#5C7A5B",
  butter: "#E8B858",
  warmOverlay: "rgba(31, 26, 23, 0.58)",
  cardGlass: "rgba(250, 245, 236, 0.94)",
} as const;

export const FONTS = {
  display: '"Playfair Display", Georgia, "Times New Roman", serif',
  sans: '"Inter", "Helvetica Neue", Arial, sans-serif',
} as const;

export const TEXT_SHADOW =
  "0 4px 18px rgba(0, 0, 0, 0.82), 0 1px 4px rgba(0, 0, 0, 0.95)";

export interface SafeZone {
  top: number;
  right: number;
  bottom: number;
  left: number;
}

export const getSafeZone = (isVertical: boolean): SafeZone =>
  isVertical
    ? { top: 180, right: 140, bottom: 320, left: 64 }
    : { top: 56, right: 72, bottom: 64, left: 72 };
