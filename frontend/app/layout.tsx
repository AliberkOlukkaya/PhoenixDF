import type {Metadata} from "next";import {Inter} from "next/font/google";import "./globals.css";import {Providers} from "@/components/providers";
const inter=Inter({subsets:["latin"],display:"swap"});
export const metadata:Metadata={title:{default:"PhoenixDF",template:"%s · PhoenixDF"},description:"AI Study Workspace",icons:{icon:"/logo-icon.png",apple:"/logo-icon.png"}};
export default function RootLayout({children}:{children:React.ReactNode}){return <html lang="tr" suppressHydrationWarning><body className={`${inter.className} min-h-screen antialiased`}><Providers>{children}</Providers></body></html>}
