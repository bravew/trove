import React from "react";
import {
  AbsoluteFill,
  Img,
  interpolate,
  spring,
  staticFile,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";
import { FONTS, PALETTE, TEXT_SHADOW } from "../theme";
import { TimelineClip } from "../types";

const SPARKLES = [
  { x: 145, y: 850, phase: 0, color: PALETTE.cream, size: 38 },
  { x: 920, y: 825, phase: 1.4, color: PALETTE.butter, size: 34 },
  { x: 860, y: 1680, phase: 2.7, color: PALETTE.cream, size: 32 },
] as const;

/** Animated photo reveal for a vertical hero still (upper-anchored spring zoom, shake/sway, shutter flash, curved arrow, doubled slogan & sparkles). */
export const HeroPhotoReveal: React.FC<{
  clip: TimelineClip;
  durationInFrames: number;
}> = ({ clip, durationInFrames }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const totalFrames = Math.max(15, durationInFrames);

  const hero = clip.heroPhoto;
  const accentColor = hero?.accent ?? PALETTE.butter;
  const scaleStart = hero?.scaleStart ?? 1.3;
  const scaleEnd = hero?.scaleEnd ?? 1.15;
  const zoomOriginY = hero?.zoomOriginY ?? 24;

  const entry = spring({
    frame,
    fps,
    config: { damping: 10, stiffness: 210, mass: 0.75 },
  });

  const entryScale = interpolate(entry, [0, 1], [scaleStart, scaleEnd]);
  const drift = interpolate(frame, [0, totalFrames], [0, 0.04], {
    extrapolateRight: "clamp",
  });
  const beatPulse = Math.pow(
    Math.max(0, Math.sin((frame / 15) * Math.PI)),
    2
  );
  const totalScale = entryScale + drift + beatPulse * 0.035;

  const impactDecay = Math.exp(-frame / 6.5);
  const impactX = Math.sin(frame * 2.15) * 22 * impactDecay;
  const impactY = Math.cos(frame * 2.65) * 18 * impactDecay;
  const impactRot = Math.sin(frame * 1.95) * 4.2 * Math.exp(-frame / 7.5);

  const swayX = Math.sin(frame * 0.38) * 11 + Math.sin(frame * 0.92) * 4;
  const swayY = Math.cos(frame * 0.46) * 10 + Math.sin(frame * 1.15) * 3.5;
  const swayRot = Math.sin(frame * 0.34) * 2.4 + Math.cos(frame * 0.78) * 0.8;

  const translateX = impactX + swayX;
  const translateY =
    impactY +
    swayY +
    interpolate(frame, [0, 14, totalFrames], [22, 0, -10], {
      extrapolateRight: "clamp",
    });
  const tilt = impactRot + swayRot;

  const flashOpacity = interpolate(frame, [0, 2, 9], [0.75, 0.45, 0], {
    extrapolateRight: "clamp",
  });

  const sunPulse = interpolate(Math.sin(frame * 0.12), [-1, 1], [0.75, 1.0]);

  const arrowPathLen = 220;
  const arrowDraw = interpolate(frame, [16, 34], [arrowPathLen, 0], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  const arrowHeadLen = 70;
  const arrowHeadDraw = interpolate(frame, [30, 38], [arrowHeadLen, 0], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  const arrowOpacity = interpolate(frame, [15, 18], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  const badgeSpring = spring({
    frame: Math.max(0, frame - 12),
    fps,
    config: { damping: 14, stiffness: 170 },
  });
  const badgeText = hero?.badge;

  return (
    <AbsoluteFill style={{ backgroundColor: PALETTE.espresso, overflow: "hidden" }}>
      <div
        style={{
          width: "100%",
          height: "100%",
          transform: `translate(${translateX}px, ${translateY}px) scale(${totalScale}) rotate(${tilt}deg)`,
          transformOrigin: `50% ${zoomOriginY}%`,
        }}
      >
        <Img
          src={staticFile(clip.src)}
          style={{
            width: "100%",
            height: "100%",
            objectFit: "cover",
          }}
        />
      </div>

      {/* Warm sunlight glow */}
      <AbsoluteFill
        style={{
          background:
            "radial-gradient(circle at 85% 12%, rgba(255, 224, 150, 0.30), transparent 55%)",
          opacity: sunPulse,
          pointerEvents: "none",
        }}
      />

      {/* Playful tilted transparent slogan tag */}
      {badgeText && (
        <div
          style={{
            position: "absolute",
            top: 625,
            left: 64,
            transform: `rotate(${-4 + Math.sin(frame * 0.42) * 2.2}deg) scale(${badgeSpring * (1 + beatPulse * 0.05)})`,
            transformOrigin: "left center",
            opacity: badgeSpring,
            pointerEvents: "none",
          }}
        >
          <div
            style={{
              fontFamily: FONTS.sans,
              fontSize: 56,
              fontWeight: 800,
              letterSpacing: "0.08em",
              color: accentColor,
              textTransform: "uppercase",
              textShadow: TEXT_SHADOW,
            }}
          >
            {badgeText}
          </div>
          <div
            style={{
              marginTop: 8,
              height: 5,
              width: `${badgeSpring * 100}%`,
              backgroundColor: accentColor,
              borderRadius: 2,
              boxShadow: "0 2px 8px rgba(0, 0, 0, 0.65)",
            }}
          />
        </div>
      )}

      {/* Hand-drawn curved arrow pointing toward the dish */}
      <svg
        width={200}
        height={220}
        viewBox="0 0 200 220"
        style={{
          position: "absolute",
          left: 755,
          top: 610,
          overflow: "visible",
          opacity: arrowOpacity,
          filter: "drop-shadow(0 3px 10px rgba(0, 0, 0, 0.78))",
          pointerEvents: "none",
        }}
      >
        <path
          d="M 140 16 C 175 82, 148 152, 86 196"
          fill="none"
          stroke={accentColor}
          strokeWidth={6}
          strokeLinecap="round"
          strokeDasharray={arrowPathLen}
          strokeDashoffset={arrowDraw}
        />
        <path
          d="M 64 176 L 86 196 L 112 178"
          fill="none"
          stroke={accentColor}
          strokeWidth={6}
          strokeLinecap="round"
          strokeLinejoin="round"
          strokeDasharray={arrowHeadLen}
          strokeDashoffset={arrowHeadDraw}
        />
      </svg>

      {/* Twinkling 4-point sparkles */}
      {SPARKLES.map((sp, i) => {
        const appear = interpolate(frame, [10 + i * 3, 18 + i * 3], [0, 1], {
          extrapolateLeft: "clamp",
          extrapolateRight: "clamp",
        });
        const pulse = interpolate(
          Math.sin(frame * 0.24 + sp.phase),
          [-1, 1],
          [0.55, 1.15]
        );
        const rot = frame * 1.4 + i * 25;
        return (
          <svg
            key={i}
            width={sp.size}
            height={sp.size}
            viewBox="0 0 40 40"
            style={{
              position: "absolute",
              left: sp.x - sp.size / 2,
              top: sp.y - sp.size / 2,
              opacity: appear * interpolate(pulse, [0.55, 1.15], [0.65, 1]),
              transform: `scale(${appear * pulse}) rotate(${rot}deg)`,
              filter: "drop-shadow(0 0 8px rgba(255, 224, 150, 0.85))",
              pointerEvents: "none",
            }}
          >
            <path
              d="M20 2 L24 16 L38 20 L24 24 L20 38 L16 24 L2 20 L16 16 Z"
              fill={sp.color}
            />
          </svg>
        );
      })}

      {/* Camera shutter flash */}
      <AbsoluteFill
        style={{
          backgroundColor: PALETTE.cream,
          opacity: flashOpacity,
          pointerEvents: "none",
        }}
      />
    </AbsoluteFill>
  );
};
