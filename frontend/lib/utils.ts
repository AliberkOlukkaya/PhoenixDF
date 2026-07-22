export function cn(...v:Array<string|false|null|undefined>){return v.filter(Boolean).join(" ")}
export function dateText(v?:string){return v?new Intl.DateTimeFormat("tr-TR",{dateStyle:"medium"}).format(new Date(v)):"—"}
