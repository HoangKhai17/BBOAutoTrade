export default {
  content: ['./index.html', './src/**/*.{js,jsx}'],
  theme: { extend: {
    colors: { bg:'#eef0f6', line:'#e4e7ef', ink:'#141a2e', sub:'#4a5470', mute:'#8791a8', accent:'#4f46e5', accentbg:'#eceeff', up:'#13803f', upbg:'#e4f5ea', down:'#d92d3a', downbg:'#fdeaec' },
    fontFamily: { sans:['Inter','Noto Sans','ui-sans-serif','system-ui','sans-serif'], mono:['JetBrains Mono','ui-monospace','Menlo','monospace'] },
    // ---- layout tokens (no hard-coded values in JSX) ----
    screens: { '3xl': '1600px' },
    gridTemplateColumns: {
      dash: '340px 1fr',              // Tổng quan: KPI | chart (xl+)
      cfg: '200px 1fr',              // Cấu hình: nav | nội dung (md+)
      'cfg-wide': '240px 1fr 300px', // Cấu hình: nav | nội dung | hướng dẫn (3xl+)
      'cfg-row': '1fr minmax(220px,420px)', // một dòng cấu hình: nhãn | field
    },
    gridTemplateRows: {
      ctl: 'auto auto 1fr auto',     // Điều khiển (mobile)
      'ctl-lg': 'auto 1fr auto',     // Điều khiển (lg+)
    },
    height: { dash: '300px', log: '320px' },   // khối trên Tổng quan · khung Nhật ký (mobile)
  } },
  plugins: [],
}
