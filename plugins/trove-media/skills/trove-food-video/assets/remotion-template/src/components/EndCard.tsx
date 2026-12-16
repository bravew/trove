import React from "react";
import {
  AbsoluteFill,
  interpolate,
  spring,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";
import { FONTS, PALETTE, TEXT_SHADOW, getSafeZone } from "../theme";
import { EndCardSpec } from "../types";
import { ChannelLogo } from "./ChannelLogo";

export const EndCard: React.FC<{
  spec: EndCardSpec;
  channelName?: string;
  channelLogo?: string;
  brandColor?: string;
}> = ({ spec, channelName, channelLogo, brandColor }) => {
  const frame = useCurrentFrame();
  const { fps, width, height } = useVideoConfig();
  const isVertical = height > width;
  const safe = getSafeZone(isVertical);

  const enter = spring({
    frame,
    fps,
    config: { damping: 20, stiffness: 130 },
  });

  const translateY = interpolate(enter, [0, 1], [20, 0]);

  return (
    <AbsoluteFill
      style={{
        backgroundColor: "transparent",
        justifyContent: isVertical ? "flex-end" : "center",
        alignItems: "center",
        padding: isVertical
          ? `${safe.top}px 80px 320px 80px`
          : `${safe.top}px ${safe.right}px ${safe.bottom}px ${safe.left}px`,
        opacity: enter,
      }}
    >
      <div
        style={{
          transform: `translateY(${translateY}px)`,
          backgroundColor: "transparent",
          color: PALETTE.cream,
          maxWidth: isVertical ? 880 : 1400,
          textAlign: "center",
          textShadow: TEXT_SHADOW,
        }}
      >
        {channelLogo && (
          <div
            style={{
              display: "flex",
              justifyContent: "center",
              marginBottom: 22,
            }}
          >
            <ChannelLogo
              src={channelLogo}
              size={isVertical ? 176 : 224}
              borderWidth={5}
            />
          </div>
        )}
        {channelName && (
          <div
            style={{
              fontFamily: FONTS.sans,
              fontSize: isVertical ? 48 : 52,
              fontWeight: 800,
              letterSpacing: "0.16em",
              color: brandColor ?? PALETTE.butter,
              textTransform: "uppercase",
              marginBottom: 20,
            }}
          >
            {channelName}
          </div>
        )}
        <div
          style={{
            fontFamily: FONTS.display,
            fontSize: isVertical ? 64 : 84,
            fontWeight: 700,
            lineHeight: 1.1,
            marginBottom: 20,
          }}
        >
          {spec.headline}
        </div>
        {spec.cta && (
          <div
            style={{
              fontFamily: FONTS.sans,
              fontSize: isVertical ? 30 : 34,
              fontWeight: 600,
              color: PALETTE.cream,
              marginBottom: spec.nextVideo ? 22 : 0,
            }}
          >
            {spec.cta}
          </div>
        )}
        {spec.nextVideo && (
          <div
            style={{
              display: "inline-block",
              backgroundColor: "transparent",
              color: PALETTE.butter,
              fontFamily: FONTS.sans,
              fontSize: isVertical ? 24 : 28,
              fontWeight: 700,
              padding: 0,
            }}
          >
            {spec.nextVideo}
          </div>
        )}
      </div>
    </AbsoluteFill>
  );
};
