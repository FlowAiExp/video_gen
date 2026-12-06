import React from "react";
import {
  AbsoluteFill,
  Img,
  interpolate,
  spring,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";
import type { BrandConfig, RenderShot, SafeZoneSpec } from "../types";
import type { CategoryTheme } from "../themes";

interface CtaEndCardShotProps {
  shot: RenderShot;
  brand: BrandConfig;
  safeZone: SafeZoneSpec;
  theme: CategoryTheme;
  isLandscape: boolean;
}

export const CtaEndCardShot: React.FC<CtaEndCardShotProps> = ({
  shot,
  brand,
  safeZone,
  theme,
  isLandscape,
}) => {
  const frame = useCurrentFrame();
  const { width, height, fps } = useVideoConfig();
  const s = Math.min(width, height) / 1080;

  const cardSpring = spring({
    frame,
    fps,
    config: { damping: 15, stiffness: 150 },
  });
  const scaleIn = interpolate(cardSpring, [0, 1], [0.9, 1]);
  const pulse = 1 + Math.sin(frame / 7) * 0.035;

  const productVisual = shot.productCutoutUrl || shot.mediaUrl;
  const padTop = isLandscape ? Math.round(56 * s) : Math.max(Math.round(safeZone.top * 0.72), Math.round(140 * s));
  const padBottom = isLandscape ? Math.round(72 * s) : Math.max(Math.round(safeZone.bottom * 0.62), Math.round(280 * s));
  const padSide = Math.round(56 * s);

  return (
    <AbsoluteFill
      style={{
        background: theme.bgGradient,
        overflow: "hidden",
        fontFamily: theme.fontFamily,
      }}
    >
      {/* Subtle radial spotlight behind product */}
      <div
        style={{
          position: "absolute",
          inset: 0,
          background: `radial-gradient(circle at ${
            isLandscape ? "28% 50%" : "50% 40%"
          }, ${theme.accent}3A 0%, transparent 62%)`,
          pointerEvents: "none",
        }}
      />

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
          gap: isLandscape ? Math.round(72 * s) : Math.round(40 * s),
          transform: `scale(${scaleIn})`,
        }}
      >
        {/* Sharp Large Product Cutout */}
        {productVisual && (
          <div
            style={{
              width: isLandscape ? "44%" : "82%",
              height: isLandscape ? "82%" : Math.round(560 * s),
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
            }}
          >
            <Img
              src={productVisual}
              style={{
                maxWidth: "100%",
                maxHeight: "100%",
                objectFit: "contain",
                filter: "drop-shadow(0 30px 48px rgba(0,0,0,0.62))",
              }}
            />
          </div>
        )}

        {/* Brand + Headline + CTA Button */}
        <div
          style={{
            display: "flex",
            flexDirection: "column",
            alignItems: isLandscape ? "flex-start" : "center",
            textAlign: isLandscape ? "left" : "center",
            gap: Math.round(26 * s),
            flex: isLandscape ? 1 : "0 0 auto",
          }}
        >
          {shot.badgeText && (
            <div
              style={{
                backgroundColor: theme.badgeBg,
                color: theme.badgeText,
                fontSize: Math.round(28 * s),
                fontWeight: 800,
                letterSpacing: 1.5,
                padding: `${Math.round(12 * s)}px ${Math.round(28 * s)}px`,
                borderRadius: 999,
                textTransform: "uppercase",
              }}
            >
              {shot.badgeText}
            </div>
          )}

          <div style={{ display: "flex", alignItems: "center", gap: Math.round(16 * s) }}>
            {brand.logoUrl && (
              <Img
                src={brand.logoUrl}
                style={{ height: Math.round(56 * s), width: "auto", objectFit: "contain" }}
              />
            )}
            <span
              style={{
                color: theme.textSecondary,
                fontSize: Math.round(40 * s),
                fontWeight: 800,
                letterSpacing: 2,
                textTransform: "uppercase",
              }}
            >
              {brand.name}
            </span>
          </div>

          <div
            style={{
              color: theme.textPrimary,
              fontSize: Math.round((isLandscape ? 64 : 68) * s),
              fontWeight: 900,
              lineHeight: 1.12,
              letterSpacing: -1,
            }}
          >
            {shot.headline || "READY TO UPGRADE?"}
          </div>

          <div
            style={{
              marginTop: Math.round(8 * s),
              transform: `scale(${pulse})`,
              backgroundColor: theme.accent,
              color: theme.accentText,
              fontSize: Math.round((isLandscape ? 44 : 50) * s),
              fontWeight: 900,
              padding: `${Math.round(26 * s)}px ${Math.round(68 * s)}px`,
              borderRadius: 999,
              boxShadow: `0 18px 42px ${theme.accent}66`,
              letterSpacing: 0.5,
            }}
          >
            {shot.ctaText || "Shop Now →"}
          </div>
        </div>
      </div>
    </AbsoluteFill>
  );
};
