import React from 'react';
import { Radio, Forward, Music2, Film, FolderUp, FileText, Image, RadioTower } from 'lucide-react';
import { isScan } from './jobs';

function Archive() {
  return (
    <svg viewBox="0 0 48 48" fill="none" aria-hidden="true">
      <path
        d="M2 13a5 5 0 0 1 5-5h10c3 0 4 4 7 4h17a5 5 0 0 1 5 5v19a5 5 0 0 1-5 5H7a5 5 0 0 1-5-5z"
        fill="#df8b1d"
      />
      <rect x="5" y="14" width="38" height="20" rx="2" fill="#fff5d5" />
      <rect x="2" y="16" width="44" height="25" rx="4.8" fill="currentColor" />
      <path d="M3 19q1-3 4-3h34q3 0 4 3" stroke="#ffe5a2" strokeWidth="1.2" />
      <path d="M32 16v12m-3-11h6m-6 4h6m-6 4h6" stroke="#9e6715" strokeWidth="1.6" />
      <rect
        x="28.5"
        y="27"
        width="7"
        height="8"
        rx="2"
        fill="#fff7d9"
        stroke="#ba872e"
        strokeWidth="1.3"
      />
      <rect x="30.2" y="31.4" width="3.6" height="1.65" rx=".75" fill="#bc8743" />
    </svg>
  );
}
function getType(name) {
  const ext = name.match(/\.([a-z0-9]{1,8})$/i)?.[1].toLowerCase();
  if (['iso', 'img', 'dmg'].includes(ext)) return 'iso';
  if (['zip', 'rar', '7z', 'tar', 'gz', 'xz'].includes(ext)) return 'zip';
  if (['mp3', 'wav', 'ogg', 'flac', 'm4a', 'opus'].includes(ext)) return 'flac';
  if (['webp', 'jpg', 'jpeg', 'gif', 'png', 'avif'].includes(ext)) return 'image';
  if (['mp4', 'avi', 'webm', 'mov', 'mkv'].includes(ext)) return 'video';
  return 'pdf';
}
export function FileArt({ job: j }) {
  const role =
    j.kind === 'listen'
      ? 'listen'
      : j.kind === 'forward'
        ? j.mode === 'upload' || (!j.mode && j.from === 'config')
          ? 'upload'
          : 'forward'
        : isScan(j)
          ? 'channel'
          : getType(j.name);
  const Icon =
    { listen: Radio, forward: Forward, upload: FolderUp, flac: Music2, pdf: FileText, image: Image, channel: RadioTower }[
      role
    ] || Film;
  return (
    <span className={'art ' + role} aria-hidden="true">
      {role === 'iso' ? (
        <span className="disc">
          <i />
        </span>
      ) : role === 'zip' ? (
        <Archive />
      ) : (
        <Icon strokeWidth={1.9} size={22} />
      )}
    </span>
  );
}
