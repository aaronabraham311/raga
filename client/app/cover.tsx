import { memo, useId } from "react";

// A deterministic sleeve for each local song. No cover art or metadata leaves Studio.
const palettes = [
  ["#ebbac4", "#ffd556", "#aa6663", "#75405e", "#292549"],
  ["#bcdba3", "#f3edc2", "#93b78a", "#335b47", "#133f3f"],
  ["#f0dfbf", "#ff5929", "#8bad77", "#357765", "#0b3737"],
  ["#eed1eb", "#ff633f", "#bd79ca", "#713f96", "#341d56"],
  ["#c7bbed", "#ffffff", "#b596f5", "#a08fd3", "#191858"],
  ["#ffd6cb", "#fa7526", "#ca764d", "#c55017", "#631921"],
  ["#ffb48a", "#fff2b1", "#ed6240", "#b8292a", "#4d162c"],
  ["#2335ad", "#efffd7", "#939ffc", "#5665e9", "#101957"],
  ["#fed7db", "#ff7628", "#e9809d", "#a74b74", "#352543"],
  ["#e9d2bd", "#af3026", "#c07960", "#924537", "#442848"],
  ["#ffd45f", "#fff8db", "#f28a31", "#bd451f", "#5f1b30"],
  ["#93cbd6", "#fff9de", "#5594bb", "#2a5573", "#172845"],
];
export const Cover = memo(function Cover({ song }: { song: string }) {
  const id = useId();
  let seed = 0;
  for (const char of song) seed = (seed * 31 + char.charCodeAt(0)) >>> 0;
  const [sky, sun, ...colors] = palettes[seed % palettes.length];
  const style = seed % 3;
  const phase = (seed % 101) / 15;
  return (
    <svg
      aria-hidden="true"
      className="cover"
      viewBox="0 0 400 300"
      preserveAspectRatio="xMidYMid slice"
    >
      <defs>
        <filter id={id}>
          <feTurbulence
            type="fractalNoise"
            baseFrequency=".64"
            numOctaves="3"
            stitchTiles="stitch"
          />
        </filter>
        <linearGradient id={id + "sky"} x2="0" y2="1">
          <stop stopColor={sky} />
          <stop offset="1" stopColor={sun} />
        </linearGradient>
      </defs>
      <rect width="400" height="300" fill={"url(#" + id + "sky)"} />
      {style === 1 ? (
        <>
          {Array.from({ length: 38 }, (_, n) => (
            <ellipse
              key={n}
              cx={195 + 48 * Math.sin(phase + n * 0.048)}
              cy={152 + n * 2}
              rx={40 + n * 5}
              ry={44 + n * 2}
              transform={"rotate(" + (-58 + n * 2) + " 200 150)"}
              stroke={n < 17 ? sun : colors[2]}
              strokeWidth={n < 17 ? 1.5 : 2.8}
              fill="none"
            />
          ))}
          <circle cx="205" cy="142" r="43" fill={sun} />
        </>
      ) : (
        <>
          <circle
            cx={style === 0 ? 263 : 136}
            cy={style === 0 ? 118 : 132}
            r={style === 0 ? 74 : 87}
            fill={sun}
          />
          {colors.map((color, i) => {
            const y = 133 + i * 50;
            const d =
              style === 0
                ? "M-5 " +
                  (y + 15) +
                  " Q 110 " +
                  (y - 103 + 35 * Math.sin(phase + i * 3)) +
                  " 217 " +
                  y +
                  " T 405 " +
                  (y - 24)
                : "M-5 " +
                  (y + 23) +
                  " C 120 " +
                  (y - 132 + i * 80) +
                  " 190 " +
                  (y + 145 - i * 50) +
                  " 405 " +
                  (y - 80);
            return (
              <g key={i}>
                <path fill={color} d={d + " V310 H-5Z"} />
                {Array.from({ length: 18 }, (_, n) => (
                  <path
                    key={n}
                    fill="none"
                    stroke={sky}
                    strokeOpacity=".48"
                    strokeWidth=".9"
                    d={d}
                    transform={"translate(0 " + (n * 5 + 2) + ")"}
                  />
                ))}
              </g>
            );
          })}
        </>
      )}
      <rect
        width="100%"
        height="100%"
        opacity=".23"
        filter={"url(#" + id + ")"}
        style={{ mixBlendMode: "multiply" }}
      />
    </svg>
  );
});
