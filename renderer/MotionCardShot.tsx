import React from "react";
import {
  AbsoluteFill,
  Img,
  interpolate,
  spring,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";
import type { RenderShot, SafeZoneSpec } from "../types";
import type { CategoryTheme } from "../themes";

interface MotionCardShotProps {
  shot: RenderShot;
  safeZone: SafeZoneSpec;
  theme: CategoryTheme;
  isLandscape: boolean;
}

export const MotionCardShot: React.FC<MotionCardShotProps> = ({
  shot,
  safeZone,
  theme,
  isLandscape,
}) => {
  const frame = useCurrentFrame();
  const { width, height, fps } = useVideoConfig();
  const s = Math.min(width, height) / 1080;

  const productPop = spring({
    frame,
    fps,
    config: { damping: 14, stiffness: 120 },
  });
  const productScale = interpolate(productPop, [0, 1], [0.9, 1.0]);
  const floatY = Math.sin(frame / 12) * (10 * s);

  const bullets = shot.bullets?.length
    ? shot.bullets.slice(0, 3)
    : ["Premium Export Quality", "Built for Daily Performance", "Direct Factory Value"];

  const productVisual = shot.productCutoutUrl || shot.mediaUrl;

  // Keep balanced horizontal framing and generous vertical space so product & text read large and crisp
  const padTop = isLandscape ? Math.max(safeZone.top, Math.round(48 * s)) : Math.max(Math.round(safeZone.top * 0.72), Math.round(140 * s));
  const padBottom = isLandscape ? Math.max(safeZone.bottom + Math.round(56 * s), Math.round(110 * s)) : Math.max(Math.round(safeZone.bottom * 0.62), Math.round(300 * s));
  const padSide = isLandscape ? Math.max(safeZone.left, Math.round(64 * s)) : Math.round(56 * s);

  return (
    <AbsoluteFill style={{ background: theme.bgGradient, overflow: "hidden" }}>
      {/* Soft blurred scene backdrop */}
      {shot.mediaUrl && (
        <Img
          src={shot.mediaUrl}
          style={{
            position: "absolute",
            inset: -24,
            width: "calc(100% + 48px)",
            height: "calc(100% + 48px)",
            objectFit: "cover",
            filter: "blur(20px) brightness(0.42)",
            transform: "scale(1.06)",
          }}
        />
      )}

      {/* Balanced High-Impact Grid */}
      <div
        style={{
          position: "absolute",
          top: padTop,
          bottom: padBottom,
          left: padSide,
          right: padSide,
          display: "flex",
          flexDirection: isLandscape ? "row" : "column",
          alignItems: "center",
          justifyContent: "center",
          gap: isLandscape ? Math.round(56 * s) : Math.round(34 * s),
          overflow: "hidden",
          fontFamily: theme.fontFamily,
        }}
      >
        {/* Crisp Large Product Showcase (100% Zero Deformation) */}
        <div
          style={{
            flex: isLandscape ? "0 0 46%" : "0 0 auto",
            width: isLandscape ? "46%" : "86%",
            height: isLandscape ? "84%" : Math.round(560 * s),
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            transform: `scale(${productScale}) translateY(${floatY}px)`,
          }}
        >
          {productVisual ? (
            <Img
              src={productVisual}
              style={{
                maxWidth: "100%",
                maxHeight: "100%",
                objectFit: "contain",
                filter: "drop-shadow(0 30px 48px rgba(0, 0, 0, 0.6))",
              }}
            />
          ) : (
            <div
              style={{
                width: Math.round(360 * s),
                height: Math.round(360 * s),
                borderRadius: Math.round(32 * s),
                border: `2px dashed ${theme.accent}`,
                display: "flex",
                alignItems: "center",
                justifyContent: "center",
                color: theme.textSecondary,
                fontSize: Math.round(32 * s),
              }}
            >
              Product Visual
            </div>
          )}
        </div>

        {/* Staggered High-Contrast Benefit Pills */}
        <div
          style={{
            flex: isLandscape ? 1 : "0 0 auto",
            width: "100%",
            display: "flex",
            flexDirection: "column",
            gap: Math.round(20 * s),
          }}
        >
          <div
            style={{
              color: theme.textPrimary,
              fontSize: Math.round((isLandscape ? 54 : 62) * s),
              fontWeight: 900,
              lineHeight: 1.14,
              textAlign: isLandscape ? "left" : "center",
              letterSpacing: -0.5,
              textShadow: "0 6px 20px rgba(0, 0, 0, 0.55)",
            }}
          >
            {shot.headline || "KEY HIGHLIGHTS"}
          </div>

          {bullets.map((item, idx) => {
            const delay = 6 + idx * 9;
            const enter = spring({
              frame: Math.max(0, frame - delay),
              fps,
              config: { damping: 16, stiffness: 170 },
            });
            const slideX = interpolate(enter, [0, 1], [48 * s, 0]);
            const opacity = interpolate(frame - delay, [0, 8], [0, 1], {
              extrapolateLeft: "clamp",
              extrapolateRight: "clamp",
            });

            return (
              <div
                key={idx}
                style={{
                  transform: `translateX(${slideX}px)`,
                  opacity,
                  display: "flex",
                  alignItems: "center",
                  gap: Math.round(20 * s),
                  backgroundColor: "rgba(15, 23, 42, 0.84)",
                  border: `2.5px solid ${theme.cardBorder}`,
                  borderRadius: Math.round(22 * s),
                  padding: `${Math.round(22 * s)}px ${Math.round(28 * s)}px`,
                  boxShadow: "0 14px 32px rgba(0,0,0,0.38)",
                }}
              >
                <div
                  style={{
                    width: Math.round(50 * s),
                    height: Math.round(50 * s),
                    borderRadius: 999,
                    backgroundColor: theme.accent,
                    color: theme.accentText,
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "center",
                    fontWeight: 900,
                    fontSize: Math.round(28 * s),
                    flexShrink: 0,
                  }}
                >
                  ✓
                </div>
                <span
                  style={{
                    color: "#FFFFFF",
                    fontSize: Math.round((isLandscape ? 36 : 42) * s),
                    fontWeight: 800,
                    lineHeight: 1.28,
                    display: "-webkit-box",
                    WebkitLineClamp: 2,
                    WebkitBoxOrient: "vertical",
                    overflow: "hidden",
                  }}
                >
                  {item}
                </span>
              </div>
            );
          })}
        </div>
      </div>
    </AbsoluteFill>
  );
};
