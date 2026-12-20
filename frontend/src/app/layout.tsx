import type { Metadata } from "next";
import { Inter, Instrument_Sans, JetBrains_Mono } from "next/font/google";
import { NextIntlClientProvider } from "next-intl";
import { getLocale, getMessages } from "next-intl/server";
import "./globals.css";
import { CookieBanner } from "@/components/legal/CookieBanner";
import { StructuredData } from "@/components/seo/StructuredData";
import { SentryProvider } from "@/components/providers/SentryProvider";
import { DialogProvider } from "@/components/ui/DialogProvider";

const inter = Inter({ subsets: ["latin"], variable: "--font-inter" });

const instrumentSans = Instrument_Sans({
  subsets: ["latin"],
  variable: "--font-instrument",
  display: "swap",
});

const jetbrainsMono = JetBrains_Mono({
  subsets: ["latin"],
  variable: "--font-mono",
  display: "swap",
});

export const metadata: Metadata = {
  metadataBase: new URL("https://cutcosts.tech"),
  title: {
    default: "CutCosts - Detect Orphaned Cloud Resources",
    template: "%s | CutCosts",
  },
  description: "Identify and track unused cloud resources to reduce costs across AWS, Azure, and GCP. Save up to 40% with automated orphaned resource detection and intelligent cost optimization.",
  keywords: [
    "cloud cost optimization",
    "AWS cost savings",
    "Azure cost reduction",
    "GCP waste detection",
    "orphaned resources",
    "cloud waste",
    "DevOps",
    "FinOps",
    "cloud cost management",
    "infrastructure optimization",
  ],
  authors: [{ name: "CutCosts", url: "https://cutcosts.tech" }],
  creator: "CutCosts",
  publisher: "CutCosts",
  robots: {
    index: true,
    follow: true,
    googleBot: {
      index: true,
      follow: true,
      "max-video-preview": -1,
      "max-image-preview": "large",
      "max-snippet": -1,
    },
  },
  openGraph: {
    type: "website",
    locale: "en_US",
    url: "https://cutcosts.tech",
    siteName: "CutCosts",
    title: "CutCosts - Detect Orphaned Cloud Resources",
    description: "Identify and track unused cloud resources to reduce costs across AWS, Azure, and GCP. Save up to 40% on your cloud bills.",
    images: [
      {
        url: "/og-image.png",
        width: 1200,
        height: 630,
        alt: "CutCosts - Cloud Cost Optimization Platform",
      },
    ],
  },
  twitter: {
    card: "summary_large_image",
    title: "CutCosts - Detect Orphaned Cloud Resources",
    description: "Identify and track unused cloud resources to reduce costs across AWS, Azure, and GCP. Save up to 40% on your cloud bills.",
    images: ["/og-image.png"],
    creator: "@cutcosts",
    site: "@cutcosts",
  },
  icons: {
    icon: [
      { url: "/favicon.ico", sizes: "32x32" },
      { url: "/icon-192.png", sizes: "192x192", type: "image/png" },
      { url: "/icon-512.png", sizes: "512x512", type: "image/png" },
    ],
    apple: [
      { url: "/apple-touch-icon.png", sizes: "180x180", type: "image/png" },
    ],
  },
  manifest: "/manifest.json",
  verification: {
    // Add your verification tokens when ready
    // google: "your-google-site-verification-code",
    // yandex: "your-yandex-verification-code",
    // bing: "your-bing-verification-code",
  },
  alternates: {
    canonical: "https://cutcosts.tech",
  },
  category: "technology",
};

export const viewport = {
  width: "device-width",
  initialScale: 1,
  maximumScale: 5,
  themeColor: "#2563eb",
};

export default async function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  const locale = await getLocale();
  const messages = await getMessages();

  return (
    <html lang={locale}>
      <head>
        <StructuredData />
      </head>
      <body className={`${instrumentSans.variable} ${jetbrainsMono.variable} ${inter.variable} font-sans`}>
        <NextIntlClientProvider locale={locale} messages={messages}>
          <SentryProvider>
            {children}
            <CookieBanner />
            <DialogProvider />
          </SentryProvider>
        </NextIntlClientProvider>
      </body>
    </html>
  );
}
