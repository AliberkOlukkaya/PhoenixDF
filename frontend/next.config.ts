import type { NextConfig } from "next";
const backend=process.env.FLASK_API_ORIGIN||"http://127.0.0.1:5000";
const config:NextConfig={async rewrites(){return [{source:"/api/v1/:path*",destination:`${backend}/api/v1/:path*`}];}};
export default config;
