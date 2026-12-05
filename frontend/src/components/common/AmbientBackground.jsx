import React from 'react';

/**
 * Reusable ambient background providing the warm espresso foundation,
 * flowing luminous copper/coral ribbons, and soft radial illumination
 * matching the Morpheus reference design.
 */
export const AmbientBackground = () => {
  return (
    <div
      className="fixed inset-0 pointer-events-none z-0 overflow-hidden select-none"
      aria-hidden="true"
    >
      {/* 1. Deep Foundation Background */}
      <div className="absolute inset-0 bg-[#160E0A] dark:bg-[#160E0A] transition-colors duration-300" />

      {/* 2. Soft Ambient Radial Light Sources */}
      {/* Top-Right Amber/Coral Light Source */}
      <div
        className="absolute -top-24 -right-24 w-[750px] h-[750px] rounded-full blur-[140px] opacity-[0.25]"
        style={{
          background: 'radial-gradient(circle, #EA7957 0%, #C98560 40%, transparent 75%)',
        }}
      />

      {/* Bottom-Right Copper Sweep */}
      <div
        className="absolute -bottom-36 -right-24 w-[850px] h-[850px] rounded-full blur-[160px] opacity-[0.22]"
        style={{
          background: 'radial-gradient(circle, #F58D68 0%, #B85838 45%, transparent 75%)',
        }}
      />

      {/* Left/Sidebar Lower Illumination */}
      <div
        className="absolute top-1/2 -left-36 w-[600px] h-[600px] rounded-full blur-[150px] opacity-[0.14]"
        style={{
          background: 'radial-gradient(circle, #C26344 0%, #8C472E 50%, transparent 75%)',
        }}
      />

      {/* 3. Flowing Abstract Translucent Curved Ribbons (Reference Replica) */}
      <svg
        className="absolute inset-0 w-full h-full object-cover opacity-85"
        xmlns="http://www.w3.org/2000/svg"
        viewBox="0 0 1920 1080"
        preserveAspectRatio="none"
      >
        <defs>
          {/* Main Top-Right to Center Curved Ribbon Gradient */}
          <linearGradient id="morRibbonGrad1" x1="0%" y1="0%" x2="100%" y2="100%">
            <stop offset="0%" stopColor="#EA7957" stopOpacity="0.0" />
            <stop offset="35%" stopColor="#EA7957" stopOpacity="0.45" />
            <stop offset="65%" stopColor="#FFAB73" stopOpacity="0.65" />
            <stop offset="85%" stopColor="#C98560" stopOpacity="0.35" />
            <stop offset="100%" stopColor="#251710" stopOpacity="0.0" />
          </linearGradient>

          {/* Secondary Ribbon Wave Gradient */}
          <linearGradient id="morRibbonGrad2" x1="0%" y1="100%" x2="100%" y2="0%">
            <stop offset="0%" stopColor="#F58D68" stopOpacity="0.0" />
            <stop offset="40%" stopColor="#FFAB73" stopOpacity="0.55" />
            <stop offset="70%" stopColor="#EA7957" stopOpacity="0.40" />
            <stop offset="100%" stopColor="#18100C" stopOpacity="0.0" />
          </linearGradient>

          {/* Bottom-Right Curved Ribbon Gradient */}
          <linearGradient id="morRibbonGradBottom" x1="0%" y1="0%" x2="100%" y2="100%">
            <stop offset="0%" stopColor="#EA7957" stopOpacity="0.0" />
            <stop offset="50%" stopColor="#FFAB73" stopOpacity="0.50" />
            <stop offset="80%" stopColor="#F58D68" stopOpacity="0.60" />
            <stop offset="100%" stopColor="#C98560" stopOpacity="0.25" />
          </linearGradient>

          {/* Lower Left Subtle Ribbon */}
          <linearGradient id="morRibbonGradLeft" x1="0%" y1="100%" x2="100%" y2="0%">
            <stop offset="0%" stopColor="#C98560" stopOpacity="0.0" />
            <stop offset="50%" stopColor="#EA7957" stopOpacity="0.35" />
            <stop offset="100%" stopColor="#FFAB73" stopOpacity="0.0" />
          </linearGradient>

          {/* Soft Glow Filter for Ribbon Highlights */}
          <filter id="ribbonGlow" x="-20%" y="-20%" width="140%" height="140%">
            <feGaussianBlur stdDeviation="16" result="blur" />
            <feMerge>
              <feMergeNode in="blur" />
              <feMergeNode in="SourceGraphic" />
            </feMerge>
          </filter>

          <filter id="ribbonSoftBlur" x="-20%" y="-20%" width="140%" height="140%">
            <feGaussianBlur stdDeviation="35" />
          </filter>
        </defs>

        {/* Ambient Blurred Under-Glow Ribbons */}
        <path
          d="M 650,-80 C 1050,40 1450,220 1950,110 L 1950,340 C 1480,390 1020,240 650,160 Z"
          fill="url(#morRibbonGrad1)"
          filter="url(#ribbonSoftBlur)"
          opacity="0.6"
        />
        <path
          d="M 1200,680 C 1450,620 1720,740 1980,940 L 1980,1150 C 1600,1120 1350,960 1150,860 Z"
          fill="url(#morRibbonGradBottom)"
          filter="url(#ribbonSoftBlur)"
          opacity="0.65"
        />

        {/* Primary Sharp Illuminated Upper Ribbon Wave (Sweeping behind banner & stats) */}
        <path
          d="M 720,-60 Q 1150,120 1520,180 T 1960,140"
          fill="none"
          stroke="url(#morRibbonGrad1)"
          strokeWidth="3.5"
          filter="url(#ribbonGlow)"
        />
        <path
          d="M 680,-40 C 1080,160 1480,260 1960,200 L 1960,230 C 1460,290 1060,190 680,-10 Z"
          fill="url(#morRibbonGrad1)"
          opacity="0.45"
        />
        <path
          d="M 800,20 Q 1200,220 1600,270 T 1960,290"
          fill="none"
          stroke="url(#morRibbonGrad2)"
          strokeWidth="2"
          opacity="0.75"
        />

        {/* Secondary Delicate Ribbon Arc (Dipping towards middle right) */}
        <path
          d="M 950,140 C 1320,280 1650,360 1960,420"
          fill="none"
          stroke="url(#morRibbonGrad1)"
          strokeWidth="1.5"
          opacity="0.55"
        />

        {/* Bottom-Right Sweeping Flowing Ribbon Wave */}
        <path
          d="M 1100,720 Q 1480,680 1960,980"
          fill="none"
          stroke="url(#morRibbonGradBottom)"
          strokeWidth="4"
          filter="url(#ribbonGlow)"
        />
        <path
          d="M 1220,810 C 1520,760 1780,880 1960,1050 L 1960,1080 C 1760,910 1500,790 1200,840 Z"
          fill="url(#morRibbonGradBottom)"
          opacity="0.5"
        />
        <path
          d="M 1350,880 Q 1650,840 1960,1120"
          fill="none"
          stroke="url(#morRibbonGradBottom)"
          strokeWidth="2"
          opacity="0.6"
        />

        {/* Lower Left Sweeping Arc Behind Sidebar */}
        <path
          d="M -50,620 Q 180,740 320,950"
          fill="none"
          stroke="url(#morRibbonGradLeft)"
          strokeWidth="2"
          opacity="0.5"
          filter="url(#ribbonGlow)"
        />
      </svg>

      {/* 4. Very Subtle Micro-Dot Texture for Depth */}
      <div
        className="absolute inset-0 opacity-8"
        style={{
          backgroundImage: 'radial-gradient(circle, rgba(255, 218, 190, 0.25) 1px, transparent 1px)',
          backgroundSize: '28px 28px',
        }}
      />
    </div>
  );
};
