"use client";
import Link from "next/link";
import {useQuery} from "@tanstack/react-query";
import {ArrowRight,BookOpen,CalendarCheck,FileText,MessageSquare,Sparkles,TrendingUp} from "lucide-react";
import {api,ApiError} from "@/lib/api";
import type {DashboardData} from "@/lib/types";
import {Card,PageHeader,Skeleton} from "@/components/ui";

const FEATURES=[[FileText,"PDF çalışma alanı","Özet, quiz ve flashcard üret."],[MessageSquare,"Kaynaklı AI sohbeti","Yanıtları belgelerine dayandır."],[CalendarCheck,"Akıllı çalışma planı","Hedefini günlük görevlere böl."]] as const;

function Welcome(){return <div className="space-y-8">
 <section className="relative overflow-hidden rounded-[28px] border bg-panel px-6 py-12 shadow-soft sm:px-10 lg:py-16">
  <div className="absolute -right-16 -top-20 size-72 rounded-full bg-brand/10 blur-3xl"/>
  <div className="relative max-w-2xl"><span className="inline-flex items-center gap-2 rounded-full border border-brand/20 bg-brand/5 px-3 py-1.5 text-xs font-semibold text-brand"><Sparkles size={14}/>AI Study Workspace</span><h1 className="mt-6 text-4xl font-bold tracking-[-.04em] sm:text-5xl">Belgelerini gerçek bir öğrenme sistemine dönüştür.</h1><p className="mt-5 max-w-xl text-base leading-7 text-muted">PDF’lerini analiz et, kaynaklı sorular sor, flashcard ve quizlerle bilgini kalıcı hale getir.</p><div className="mt-8 flex flex-wrap gap-3"><Link href="/register" className="inline-flex items-center gap-2 rounded-xl bg-gradient-to-r from-brand to-accent px-5 py-3 text-sm font-semibold text-white shadow-lg shadow-brand/15">Ücretsiz başla<ArrowRight size={17}/></Link><Link href="/login" className="rounded-xl border bg-panel px-5 py-3 text-sm font-semibold transition hover:border-brand/40">Giriş yap</Link></div></div>
 </section>
 <section className="grid gap-4 md:grid-cols-3">{FEATURES.map(([Icon,title,detail])=><Card key={title} className="border-line/80 p-6 shadow-none"><span className="grid size-10 place-items-center rounded-xl bg-brand/10 text-brand"><Icon size={19}/></span><h2 className="mt-5 font-semibold">{title}</h2><p className="mt-2 text-sm leading-6 text-muted">{detail}</p></Card>)}</section>
 </div>}

export default function Dashboard(){
 const q=useQuery({queryKey:["dashboard"],queryFn:()=>api.get<DashboardData>("/dashboard"),retry:false});
 if(q.isLoading)return <div className="space-y-5"><Skeleton className="h-40"/><Skeleton className="h-64"/></div>;
 if(q.error instanceof ApiError&&q.error.status===401)return <Welcome/>;
 if(q.isError)return <Welcome/>;
 const d=q.data!,a=d.analytics||{};const stats=[["Belgeler",d.documents.length,FileText],["Bugünkü görev",d.today_tasks.length,CalendarCheck],["Sohbetler",d.recent_chats.length,MessageSquare],["Çalışma serisi",a.current_streak||0,TrendingUp]] as const;
 return <><PageHeader title={`Merhaba, ${d.user.username}`} detail="Bugünkü öğrenme akışın hazır." action={<Link href="/documents" className="inline-flex items-center gap-2 rounded-xl bg-ink px-4 py-2.5 text-sm font-semibold text-canvas transition hover:bg-brand hover:text-white"><BookOpen size={17}/>Çalışmaya başla</Link>}/><section className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">{stats.map(([label,value,Icon])=><Card key={label} className="shadow-none"><span className="grid size-10 place-items-center rounded-xl bg-brand/10 text-brand"><Icon size={18}/></span><p className="mt-6 text-3xl font-bold tracking-tight">{value}</p><p className="mt-1 text-sm text-muted">{label}</p></Card>)}</section><section className="mt-6 grid gap-5 xl:grid-cols-2"><Card className="shadow-none"><h2 className="mb-4 font-semibold">Son belgeler</h2>{d.documents.slice(0,4).map(x=><Link href={`/documents/${x.id}`} key={x.id} className="flex items-center justify-between border-t py-3 text-sm transition hover:text-brand"><span className="truncate">{x.file_name}</span><ArrowRight size={15}/></Link>)}{!d.documents.length&&<p className="text-sm text-muted">Henüz belge yok. İlk PDF’ini yükleyebilirsin.</p>}</Card><Card className="shadow-none"><h2 className="mb-4 font-semibold">Bugünün planı</h2>{d.today_tasks.slice(0,5).map((x:any)=><div key={x.id} className="border-t py-3 text-sm">{x.title||x.task_type||"Çalışma görevi"}</div>)}{!d.today_tasks.length&&<p className="text-sm text-muted">Bugün için planlanmış görev yok.</p>}</Card></section></>;
}
