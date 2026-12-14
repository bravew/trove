import React from "react";
import {
  AbsoluteFill,
  interpolate,
  spring,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";
import { FONTS, PALETTE, TEXT_SHADOW, getSafeZone } from "../theme";
import { TitleCardSpec } from "../types";
import { ChannelLogo } from "./ChannelLogo";

export const TitleCard: React.FC<{
  spec: TitleCardSpec;
  channelLogo?: string;
  brandColor?: string;
}> = ({ spec, channelLogo, brandColor }) => {
  const frame = useCurrentFrame();
  const { fps, durationInFrames, width, height } = useVideoConfig();
  const isVertical = height > width;
  const safe = getSafeZone(isVertical);

  const enter = spring({
    frame,
    fps,
    config: { damping: 18, stiffness: 140, mass: 0.9 },
  });

  const exit = interpolate(
    frame,
    [Math.max(0, durationInFrames - 10), durationInFrames],
    [1, 0],
    { extrapolateLeft: "clamp", extrapolateRight: "clamp" }
  );

  const opacity = enter * exit;
  const translateY = interpolate(enter, [0, 1], [28, 0]);

  return (
    <AbsoluteFill
      style={{
        backgroundColor: "transparent",
        justifyContent: isVertical ? "flex-start" : "center",
        alignItems: "center",
        padding: isVertical
          ? "135px 72px 320px 72px"
          : `${safe.top}px ${safe.right}px ${safe.bottom}px ${safe.left}px`,
        opacity,
      }}
    >
      <div
        style={{
          transform: `translateY(${translateY}px)`,
          backgroundColor: "transparent",
          color: PALETTE.cream,
          maxWidth: isVertical ? 900 : 1500,
          textAlign: "center",
          textShadow: TEXT_SHADOW,
        }}
      >
        {channelLogo && (
          <div
            style={{
              display: "flex",
              justifyContent: "center",
              marginBottom: isVertical ? 14 : 20,
            }}
          >
            <ChannelLogo
              src={channelLogo}
              size={isVertical ? 164 : 192}
              borderWidth={5}
            />
          </div>
        )}
        {spec.series && (
          <div
            style={{
              fontFamily: FONTS.sans,
              fontSize: isVertical ? 52 : 56,
              fontWeight: 800,
              letterSpacing: isVertical ? "0.14em" : "0.18em",
              color: brandColor ?? PALETTE.butter,
              textTransform: "uppercase",
              marginBottom: isVertical ? 12 : 18,
            }}
          >
            {spec.series}
          </div>
        )}
        <div
          style={{
            fontFamily: FONTS.display,
            fontSize: isVertical ? 86 : 108,
            fontWeight: 700,
            lineHeight: 1.04,
            marginBottom: spec.subtitle ? (isVertical ? 14 : 22) : 0,
          }}
        >
          {spec.title}
        </div>
        {spec.subtitle && (
          <div
            style={{
              fontFamily: FONTS.sans,
              fontSize: isVertical ? 32 : 36,
              fontWeight: 500,
              color: PALETTE.cream,
              lineHeight: 1.35,
            }}
          >
            {spec.subtitle}
          </div>
        )}
      </div>
    </AbsoluteFill>
  );
};
