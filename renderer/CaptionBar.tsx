import React from "react";
import { interpolate, spring, useCurrentFrame, useVideoConfig } from "remotion";
import type { CaptionSegment, CaptionStyle, SafeZoneSpec } from "../types";
import type { CategoryTheme } from "../themes";

interface CaptionBarProps {
  captions: CaptionSegment[];
  captionStyle?: CaptionStyle;
  safeZone: SafeZoneSpec;
  theme: CategoryTheme;
  isLandscape: boolean;
}

export const CaptionBar: React.FC<CaptionBarProps> = ({
  captions,
  captionStyle,
  safeZone,
  theme,
  isLandscape,
}) => {
  const frame = useCurrentFrame();
  const { width, height, fps } = useVideoConfig();
  const s = Math.min(width, height) / 1080;

  if (captionStyle?.enabled === false) return null;

  const currentMs = (frame / fps) * 1000;
  const active = captions.find(
    (seg) => currentMs >= seg.startMs && currentMs <= seg.endMs
  );
  if (!active) return null;

  const segStartFrame = Math.floor((active.startMs / 1000) * fps);
  const localFrame = Math.max(0, frame - segStartFrame);
  const pop = spring({
    frame: localFrame,
    fps,
    config: { damping: 18, stiffness: 220 },
  });
  const translateY = interpolate(pop, [0, 1], [14 * s, 0]);
  const opacity = interpolate(localFrame, [0, 4], [0, 1], {
    extrapolateRight: "clamp",
  });

  const position = captionStyle?.position ?? "bottom_compact";
  const fontSize =
    captionStyle?.fontSize ?? Math.round((isLandscape ? 36 : 44) * s);

  const verticalPosStyle: React.CSSProperties =
    position === "top"
      ? { top: safeZone.top + Math.round((isLandscape ? 110 : 185) * s) }
      : position === "bottom_safe"
        ? { bottom: safeZone.bottom + Math.round((isLandscape ? 24 : 28) * s) }
        : {
            // Default bottom_compact: crisp readable caption below center product
            bottom: Math.round((isLandscape ? 42 : 175) * s),
          };

  return (
    <div
      style={{
        position: "absolute",
        left: Math.round(44 * s),
        right: position === "bottom_safe" ? Math.max(safeZone.right, Math.round(44 * s)) : Math.round(44 * s),
        ...verticalPosStyle,
        display: "flex",
        justifyContent: "center",
        zIndex: 40,
        pointerEvents: "none",
      }}
    >
      <div
        style={{
          transform: `translateY(${translateY}px)`,
          opacity,
          backgroundColor: "rgba(15, 23, 42, 0.84)",
          color: theme.captionText,
          padding: `${Math.round(14 * s)}px ${Math.round(28 * s)}px`,
          borderRadius: Math.round(18 * s),
          border: `2px solid ${theme.accent}CC`,
          fontSize,
          fontWeight: 800,
          lineHeight: 1.32,
          textAlign: "center",
          maxWidth: "92%",
          boxShadow: "0 10px 28px rgba(0, 0, 0, 0.45)",
          fontFamily: theme.fontFamily,
          letterSpacing: 0.2,
          textShadow: "0 2px 6px rgba(0, 0, 0, 0.72)",
        }}
      >
        {active.text}
      </div>
    </div>
  );
};
