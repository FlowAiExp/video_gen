import type { CategoryId } from "./types";

export interface CategoryTheme {
  id: CategoryId;
  label: string;
  bgGradient: string;
  cardBg: string;
  cardBorder: string;
  accent: string;
  accentText: string;
  textPrimary: string;
  textSecondary: string;
  badgeBg: string;
  badgeText: string;
  captionBg: string;
  captionText: string;
  fontFamily: string;
}

const CJK_SANS =
  "'Inter', 'Noto Sans CJK SC', 'Noto Sans CJK JP', 'Noto Sans SC', 'PingFang SC', 'Microsoft YaHei', 'Helvetica Neue', Arial, sans-serif";
const CJK_SERIF =
  "'Inter', 'Noto Sans CJK SC', 'Noto Serif CJK SC', 'Noto Sans SC', 'PingFang SC', Georgia, serif";

export const CATEGORY_THEMES: Record<CategoryId, CategoryTheme> = {
  home_kitchen: {
    id: "home_kitchen",
    label: "Home & Kitchen",
    bgGradient: "linear-gradient(145deg, #2B241D 0%, #4A3B2D 55%, #1E1915 100%)",
    cardBg: "rgba(255, 250, 242, 0.92)",
    cardBorder: "rgba(217, 169, 112, 0.55)",
    accent: "#D97706",
    accentText: "#FFFFFF",
    textPrimary: "#FFFBF5",
    textSecondary: "#F3E5D0",
    badgeBg: "#FEF3C7",
    badgeText: "#92400E",
    captionBg: "rgba(28, 22, 16, 0.86)",
    captionText: "#FFFBEB",
    fontFamily: CJK_SANS,
  },
  electronics_3c: {
    id: "electronics_3c",
    label: "3C Electronics",
    bgGradient: "linear-gradient(145deg, #090D16 0%, #111D35 55%, #060911 100%)",
    cardBg: "rgba(15, 23, 42, 0.88)",
    cardBorder: "rgba(56, 189, 248, 0.55)",
    accent: "#38BDF8",
    accentText: "#082F49",
    textPrimary: "#F8FAFC",
    textSecondary: "#CBD5E1",
    badgeBg: "rgba(56, 189, 248, 0.18)",
    badgeText: "#7DD3FC",
    captionBg: "rgba(9, 13, 22, 0.88)",
    captionText: "#F8FAFC",
    fontFamily: CJK_SANS,
  },
  apparel_beauty: {
    id: "apparel_beauty",
    label: "Apparel & Beauty",
    bgGradient: "linear-gradient(145deg, #271C22 0%, #4B3540 50%, #1C1418 100%)",
    cardBg: "rgba(255, 248, 250, 0.92)",
    cardBorder: "rgba(244, 163, 188, 0.55)",
    accent: "#E11D48",
    accentText: "#FFFFFF",
    textPrimary: "#FFF5F7",
    textSecondary: "#F9D6DF",
    badgeBg: "#FFE4E6",
    badgeText: "#9F1239",
    captionBg: "rgba(24, 16, 21, 0.86)",
    captionText: "#FFF1F2",
    fontFamily: CJK_SERIF,
  },
  outdoor_sports: {
    id: "outdoor_sports",
    label: "Outdoor & Sports",
    bgGradient: "linear-gradient(145deg, #0D1F17 0%, #1A3A2A 55%, #091410 100%)",
    cardBg: "rgba(17, 36, 26, 0.9)",
    cardBorder: "rgba(249, 115, 22, 0.6)",
    accent: "#F97316",
    accentText: "#FFFFFF",
    textPrimary: "#F7FEE7",
    textSecondary: "#D9F99D",
    badgeBg: "#FFEDD5",
    badgeText: "#9A3412",
    captionBg: "rgba(10, 22, 16, 0.88)",
    captionText: "#FFFFFF",
    fontFamily: CJK_SANS,
  },
};

export function resolveTheme(
  categoryId: CategoryId,
  brandAccent?: string | null
): CategoryTheme {
  const base = CATEGORY_THEMES[categoryId] ?? CATEGORY_THEMES.electronics_3c;
  if (brandAccent && /^#[0-9a-fA-F]{6}$/.test(brandAccent)) {
    return { ...base, accent: brandAccent };
  }
  return base;
}
