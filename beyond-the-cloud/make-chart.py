"""Memory and battery temperature of the Samsung A32 during the ten-minute run, from the 104 readings as they were written down (a32-readings.csv). Draws an SVG; nothing is smoothed or left out."""
import csv, statistics
rows=list(csv.DictReader(open('a32-readings.csv'))); t=[float(r['minutes_since_start']) for r in rows]; mem=[int(r['app_memory_mb_pss']) for r in rows]; deg=[float(r['battery_temperature_c']) for r in rows]
W,H,L,R=1200,760,86,40; INK,SOFT,GRID='#191919','#666666','#e6e6e6'; x=lambda m: L+(W-L-R)*m/10.5
def panel(top,height,lo,hi,ticks,values,colour,title,fmt):
    y=lambda v: top+height-(v-lo)/(hi-lo)*height; o=[f'<text x="{L}" y="{top-22}" font-size="21" font-weight="600" fill="{INK}">{title}</text>']
    for k in ticks: o.append(f'<line x1="{L}" x2="{W-R}" y1="{y(k):.1f}" y2="{y(k):.1f}" stroke="{GRID}"/><text x="{L-12}" y="{y(k)+6:.1f}" font-size="17" text-anchor="end" fill="{SOFT}">{fmt(k)}</text>')
    o.append('<polyline fill="none" stroke="%s" stroke-width="2.5" stroke-linejoin="round" stroke-linecap="round" points="%s"/>'%(colour,' '.join(f'{x(a):.1f},{y(b):.1f}' for a,b in zip(t,values)))); return o,y
def dot(px,py,colour): return f'<circle cx="{px:.1f}" cy="{py:.1f}" r="6.5" fill="{colour}" stroke="#ffffff" stroke-width="2.5"/>'
def note(px,py,text,anchor='start'): return f'<text x="{px:.1f}" y="{py:.1f}" font-size="18" text-anchor="{anchor}" fill="{INK}">{text}</text>'
o=[f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" font-family="Helvetica Neue, Helvetica, Arial, sans-serif"><rect width="{W}" height="{H}" fill="#ffffff"/>']
a,y=panel(70,250,0,450,(0,100,200,300,400),mem,'#257de0','Memory of the whole test app, in MB',str); o+=a
p=mem.index(max(mem)); o+=[dot(x(t[p]),y(mem[p]),'#257de0'),note(x(t[p])-16,y(mem[p])+4,f'{max(mem)} in the last phase of the test','end'),note(x(4.6),y(statistics.median(mem))+40,f'middle of all readings: {statistics.median(mem):.0f}','middle')]
a,y=panel(430,220,28,32,(28,29,30,31,32),deg,'#f47230','Temperature of the battery, in °C',str); o+=a
p=deg.index(max(deg)); o+=[dot(x(t[0]),y(deg[0]),'#f47230'),note(x(t[0])+12,y(deg[0])+28,f'{deg[0]} at the first reading'),dot(x(t[p]),y(deg[p]),'#f47230'),note(x(t[p])-14,y(deg[p])-16,f'{max(deg)} at most','end')]
for m in range(0,11,2): o.append(f'<text x="{x(m):.1f}" y="682" font-size="17" text-anchor="middle" fill="{SOFT}">{m}</text>')
o+=[f'<text x="{x(10)+26:.1f}" y="682" font-size="17" fill="{SOFT}">min</text>',f'<text x="{L}" y="732" font-size="16" fill="{SOFT}">Samsung Galaxy A32 5G, Android 13. Logos 0.6.0-alpha.1, 16 December 2026, one run. {len(rows)} readings, five to six seconds apart.</text>','</svg>']
open('a32-memory-and-temperature.svg','w',encoding='utf-8').write('\n'.join(o)); print(len(rows),'readings; memory',min(mem),statistics.median(mem),max(mem),'; temperature',deg[0],max(deg),deg[-1])
