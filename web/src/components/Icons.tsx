import type { SVGProps } from "react";

type P = SVGProps<SVGSVGElement>;
const base = (p: P) => ({
  width: 16, height: 16, viewBox: "0 0 16 16", fill: "currentColor", "aria-hidden": true, ...p,
});

export const SkullIcon = (p: P) => (
  <svg {...base(p)}>
    <path d="M8 1.5c-3.3 0-5.5 2.2-5.5 5.2 0 1.7.8 3 2 3.8V13c0 .6.4 1 1 1h.8v-1.5h1V14h1.4v-1.5h1V14h.8c.6 0 1-.4 1-1v-2.5c1.2-.8 2-2.1 2-3.8 0-3-2.2-5.2-5.5-5.2Zm-2.3 7.7a1.4 1.4 0 1 1 0-2.8 1.4 1.4 0 0 1 0 2.8Zm4.6 0a1.4 1.4 0 1 1 0-2.8 1.4 1.4 0 0 1 0 2.8Z" />
  </svg>
);
export const BombIcon = (p: P) => (
  <svg {...base(p)}>
    <circle cx="7" cy="9.5" r="5" />
    <path d="M10.2 5.2 11.6 3.8l1.1 1.1-1.4 1.4zM12.8 2.2l.9-.9.9.9-.9.9zM14 4.5h1.6v1.2H14zM11.4.6h1.2v1.5h-1.4z" />
  </svg>
);
export const DefuseIcon = (p: P) => (
  <svg {...base(p)}>
    <path d="M3 2h4v3H5v2.2l4.8 4.8L8.4 13.4 3.6 8.6A2 2 0 0 1 3 7.2zM10 6.5 13.5 3l1 1L11 7.5zM9.8 9.6l2.1-2.1 3 3a1.5 1.5 0 0 1-2.1 2.1z" />
  </svg>
);
export const ClockIcon = (p: P) => (
  <svg {...base(p)}>
    <path d="M8 1.5a6.5 6.5 0 1 0 0 13 6.5 6.5 0 0 0 0-13Zm0 1.6a4.9 4.9 0 1 1 0 9.8 4.9 4.9 0 0 1 0-9.8ZM7.2 4.5v4.2l3 1.8.8-1.3-2.2-1.3V4.5z" />
  </svg>
);
export const UploadIcon = (p: P) => (
  <svg {...base(p)}>
    <path d="M8 1 3.5 5.5l1.1 1.1L7.2 4v7h1.6V4l2.6 2.6 1.1-1.1zM2 12.5V15h12v-2.5h-1.6v.9H3.6v-.9z" />
  </svg>
);
export const HeadshotIcon = (p: P) => (
  <svg {...base(p)}>
    <path d="M8 2a6 6 0 1 0 0 12A6 6 0 0 0 8 2Zm0 1.5V6M8 10v2.5M3.5 8H6M10 8h2.5" stroke="currentColor" strokeWidth="1.4" fill="none" />
    <circle cx="8" cy="8" r="1.3" />
  </svg>
);
export const GlobeIcon = (p: P) => (
  <svg {...base(p)}>
    <path d="M8 1.5a6.5 6.5 0 1 0 0 13 6.5 6.5 0 0 0 0-13Zm4.8 5.7h-2.1a10 10 0 0 0-.9-3.9 5 5 0 0 1 3 3.9ZM8 3.1c.6.8 1.1 2.3 1.2 4.1H6.8C6.9 5.4 7.4 3.9 8 3.1ZM6.2 3.3a10 10 0 0 0-.9 3.9H3.2a5 5 0 0 1 3-3.9ZM3.2 8.8h2.1c.1 1.5.4 2.9.9 3.9a5 5 0 0 1-3-3.9ZM8 12.9c-.6-.8-1.1-2.3-1.2-4.1h2.4c-.1 1.8-.6 3.3-1.2 4.1Zm1.8-.2c.5-1 .8-2.4.9-3.9h2.1a5 5 0 0 1-3 3.9Z" />
  </svg>
);
export const CameraIcon = (p: P) => (
  <svg {...base(p)}>
    <path d="M1.5 4.5h9v7h-9zM11.5 7l3-2v6l-3-2z" />
  </svg>
);

export function ReasonIcon({ reason, ...p }: { reason: string } & P) {
  switch (reason) {
    case "bomb_exploded":
      return <BombIcon {...p} />;
    case "bomb_defused":
      return <DefuseIcon {...p} />;
    case "time_ran_out":
      return <ClockIcon {...p} />;
    default:
      return <SkullIcon {...p} />;
  }
}
