import React from "react";
import {
  AbsoluteFill,
  interpolate,
  spring,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";
import { FONTS, PALETTE, TEXT_SHADOW, getSafeZone } from "../theme";
import { AnnotationSpec } from "../types";

export const AnnotationPop: React.FC<{ spec: AnnotationSpec }> = ({
  spec,
}) => {
  const frame = useCurrentFrame();
  const { fps, durationInFrames, width, height } = useVideoConfig();
  const isVertical = height > width;
  const safe = getSafeZone(isVertical);
  const pos = spec.position ?? "top-right";

  const enter = spring({
    frame,
    fps,
    config: { damping: 14, stiffness: 200 },
  });

  const exit = interpolate(
    frame,
    [Math.max(0, durationInFrames - 7), durationInFrames],
    [1, 0],
    { extrapolateLeft: "clamp", extrapolateRight: "clamp" }
  );

  const scale = interpolate(enter, [0, 1], [0.9, 1]);
  const isBottom = pos.startsWith("bottom");
  const isRight = pos.endsWith("right");

  return (
    <AbsoluteFill
      style={{
        pointerEvents: "none",
        justifyContent: isBottom ? "flex-end" : "flex-start",
        alignItems: isRight ? "flex-end" : "flex-start",
        paddingTop: safe.top,
        paddingRight: safe.right,
        paddingBottom: safe.bottom,
        paddingLeft: safe.left,
        opacity: enter * exit,
      }}
    >
      <div
        style={{
          transform: `scale(${scale}) rotate(-0.5deg)`,
          backgroundColor: "transparent",
          color: PALETTE.cream,
          maxWidth: isVertical ? 700 : 1240,
          textAlign: isRight ? "right" : "left",
          textShadow: TEXT_SHADOW,
        }}
      >
        {spec.tag && (
          <div
            style={{
              fontFamily: FONTS.sans,
              fontSize: isVertical ? 36 : 44,
              fontWeight: 800,
              letterSpacing: "0.16em",
              color: PALETTE.butter,
              textTransform: "uppercase",
              marginBottom: 8,
            }}
          >
            {spec.tag}
          </div>
        )}
        <div
          style={{
            fontFamily: FONTS.sans,
            fontSize: isVertical ? 56 : 72,
            fontWeight: 700,
            lineHeight: 1.12,
          }}
        >
          {spec.text}
        </div>
      </div>
    </AbsoluteFill>
  );
};
