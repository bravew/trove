import React from "react";
import {
  AbsoluteFill,
  interpolate,
  spring,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";
import { FONTS, PALETTE, TEXT_SHADOW, getSafeZone } from "../theme";
import { IngredientSpec } from "../types";

export const IngredientCallout: React.FC<{ spec: IngredientSpec }> = ({
  spec,
}) => {
  const frame = useCurrentFrame();
  const { fps, durationInFrames, width, height } = useVideoConfig();
  const isVertical = height > width;
  const safe = getSafeZone(isVertical);

  const enter = spring({
    frame,
    fps,
    config: { damping: 18, stiffness: 170 },
  });

  const exit = interpolate(
    frame,
    [Math.max(0, durationInFrames - 8), durationInFrames],
    [1, 0],
    { extrapolateLeft: "clamp", extrapolateRight: "clamp" }
  );

  const translateY = interpolate(enter, [0, 1], [24, 0]);

  return (
    <AbsoluteFill
      style={{
        pointerEvents: "none",
        justifyContent: "flex-end",
        alignItems: "flex-start",
        paddingBottom: safe.bottom,
        paddingLeft: safe.left,
        paddingRight: safe.right,
        opacity: enter * exit,
      }}
    >
      <div
        style={{
          transform: `translateY(${translateY}px)`,
          backgroundColor: "transparent",
          color: PALETTE.cream,
          maxWidth: isVertical ? 880 : 1740,
          lineHeight: 1.08,
          textShadow: TEXT_SHADOW,
        }}
      >
        <div
          style={{
            display: "flex",
            alignItems: "baseline",
            gap: isVertical ? 18 : 24,
            flexWrap: "wrap",
          }}
        >
          <span
            style={{
              fontFamily: FONTS.sans,
              fontSize: isVertical ? 58 : 76,
              fontWeight: 800,
              color: PALETTE.butter,
            }}
          >
            {spec.amount}
          </span>
          <span
            style={{
              fontFamily: FONTS.display,
              fontSize: isVertical ? 76 : 104,
              fontWeight: 700,
            }}
          >
            {spec.name}
          </span>
        </div>
        {spec.note && (
          <div
            style={{
              fontFamily: FONTS.sans,
              fontSize: isVertical ? 44 : 56,
              fontWeight: 500,
              color: PALETTE.cream,
              marginTop: 10,
              fontStyle: "italic",
            }}
          >
            {spec.note}
          </div>
        )}
      </div>
    </AbsoluteFill>
  );
};
