"use client";
import type {StructuredSummary} from "@/lib/types";
import {Button,Card,Empty} from "@/components/ui";
import {Download,Copy} from "lucide-react";
import {MarkdownContent,markdownAnchor} from "./markdown-content";
type Mode="concise"|"detailed"|"comprehensive";
export function SummaryView({summary,onRetry,retrying,mode,onMode}:{summary?:string|StructuredSummary;onRetry:()=>void;retrying:boolean;mode:Mode;onMode:(mode:Mode)=>void}){
 const markdown=typeof summary==="string"?summary:summary?.full_markdown;
 const toc=(markdown?.match(/^#{2,3}\s+.+$/gm)||[]).map(line=>line.replace(/^#+\s*/,""));
 const copy=()=>markdown&&navigator.clipboard.writeText(markdown);
 const download=()=>{if(!markdown)return;const url=URL.createObjectURL(new Blob([markdown],{type:"text/markdown;charset=utf-8"})),link=document.createElement("a");link.href=url;link.download="phoenixdf-ozet.md";link.click();URL.revokeObjectURL(url)};
 const controls=<div className="mb-5 flex flex-wrap items-center gap-2"><div className="flex rounded-xl border bg-panel p-1">{([['concise','Kısa'],['detailed','Ayrıntılı'],['comprehensive','Kapsamlı']] as const).map(([value,label])=><button key={value} onClick={()=>onMode(value)} className={`rounded-lg px-3 py-2 text-sm ${mode===value?"bg-ink text-canvas":"text-muted"}`}>{label}</button>)}</div><Button onClick={onRetry} disabled={retrying} variant="secondary">{retrying?"Oluşturuluyor…":summary?"Yeniden oluştur":"Özet oluştur"}</Button>{markdown&&<><Button onClick={copy} variant="ghost"><Copy size={16}/>Kopyala</Button><Button onClick={download} variant="ghost"><Download size={16}/>Markdown indir</Button></>}</div>;
 if(!summary)return <div>{controls}<Empty title={retrying?"Özet hazırlanıyor…":"Özet oluşturulamadı"} detail={retrying?"Belgenin tüm bölümleri sırayla analiz ediliyor.":"Diğer materyalleri kullanmaya devam edebilirsiniz."}/></div>;
 if(markdown)return <div>{controls}{typeof summary!=="string"&&<div className="mb-5 grid gap-3 sm:grid-cols-4">{[["Kelime",summary.word_count],["Okuma",summary.word_count?`${Math.max(1,Math.ceil(summary.word_count/220))} dk`:"—"],["Kapsam",summary.coverage_ratio!==undefined?`%${Math.round(summary.coverage_ratio*100)}`:"—"],["Mod",summary.mode||mode]].map(([label,value])=><Card key={label} className="p-4 shadow-none"><p className="text-xs text-muted">{label}</p><p className="mt-1 font-semibold">{value??"—"}</p></Card>)}</div>}{toc.length>1&&<Card className="mb-5 shadow-none"><h2 className="font-semibold">İçindekiler</h2><nav className="mt-3 grid gap-2 text-sm sm:grid-cols-2">{toc.map((heading,index)=><a key={`${heading}-${index}`} href={`#${markdownAnchor(heading)}`} className="text-muted hover:text-brand">{heading}</a>)}</nav></Card>}<Card className="p-7 shadow-none"><MarkdownContent>{markdown}</MarkdownContent></Card></div>;
 return <div>{controls}<Card className="p-7 shadow-none"><h2 className="text-xl font-semibold">Genel bakış</h2><p className="mt-3 leading-7 text-muted">{typeof summary==="string"?summary:summary.overview}</p></Card></div>
}
