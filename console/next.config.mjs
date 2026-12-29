/** @type {import('next').NextConfig} */
export default {
  reactStrictMode: true,
  // Nobody may frame the console: a hidden frame could trick a reviewer into approving.
  headers: async () => [{ source: '/:path*', headers: [
    { key: 'Content-Security-Policy', value: "frame-ancestors 'none'" },
    { key: 'X-Frame-Options', value: 'DENY' },
    { key: 'X-Content-Type-Options', value: 'nosniff' },
    { key: 'Referrer-Policy', value: 'no-referrer' },
  ] }],
};
