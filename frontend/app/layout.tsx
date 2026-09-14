import type { Metadata, Viewport } from "next";
import { Archivo, Literata } from "next/font/google";

import "@/styles/tokens.css";
import "@/styles/base.css";
import "@/styles/cursor.css";
import "@/styles/discover.css";
import "@/styles/tree.css";
import "@/styles/reader.css";
import "@/styles/terms.css";
import "@/styles/treemode.css";
import "@/styles/selector.css";
import "@/styles/login.css";
import "@/styles/welcome.css";
import "@/styles/memory.css";

import { AuthProvider } from "@/components/auth/AuthProvider";

/* Literata was drawn for long-form reading on screens — it is the reason
   the Kindle mode holds up at 19px for half an hour. Archivo is the
   machine voice: system status, controls, labels. Two families, two
   clearly separate jobs. */
const literata = Literata({
  subsets: ["latin"],
  weight: ["300", "400", "500", "600"],
  style: ["normal", "italic"],
  variable: "--font-read",
  display: "swap",
});

const archivo = Archivo({
  subsets: ["latin"],
  weight: ["400", "500", "600"],
  variable: "--font-system",
  display: "swap",
});

export const metadata: Metadata = {
  title: "Think Tree — Learn deep",
  description: "Turn any question into a world of understanding.",
};

export const viewport: Viewport = {
  themeColor: "#04060d",
  width: "device-width",
  initialScale: 1,
  viewportFit: "cover",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" className={`${literata.variable} ${archivo.variable}`}>
      <body>
        <AuthProvider>{children}</AuthProvider>
      </body>
    </html>
  );
}
