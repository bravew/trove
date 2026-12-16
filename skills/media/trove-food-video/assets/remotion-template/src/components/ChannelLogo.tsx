import React from "react";
import { Img, staticFile } from "remotion";
import { PALETTE } from "../theme";

/** Circular channel badge with subtle edge crop to hide square corner matte. */
export const ChannelLogo: React.FC<{
  src: string;
  size: number;
  borderWidth?: number;
}> = ({ src, size, borderWidth = 3 }) => {
  return (
    <div
      style={{
        width: size,
        height: size,
        borderRadius: "50%",
        overflow: "hidden",
        border: `${borderWidth}px solid ${PALETTE.cream}`,
        boxShadow: "0 6px 22px rgba(0, 0, 0, 0.55)",
        flexShrink: 0,
      }}
    >
      <Img
        src={staticFile(src)}
        style={{
          width: "100%",
          height: "100%",
          objectFit: "cover",
          transform: "scale(1.07)",
        }}
      />
    </div>
  );
};
