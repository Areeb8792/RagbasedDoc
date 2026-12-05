import React from 'react';
import { Check, Sparkles } from 'lucide-react';

export const VerifiedKnowledgeFlow = () => {
  return (
    <div className="relative w-full max-w-[400px] mx-auto h-[140px] flex flex-col items-center justify-center select-none pointer-events-none mb-4">
      {/* Subtle background connecting glow */}
      <div className="absolute inset-0 flex items-center justify-center">
        <div className="w-56 h-24 bg-[#EA7957]/25 rounded-full blur-2xl" />
      </div>

      {/* SVG Connecting Thread Lines */}
      <svg className="absolute inset-0 w-full h-full" viewBox="0 0 400 140" fill="none">
        <path
          d="M 90 70 C 135 70, 155 60, 200 60 C 245 60, 265 70, 310 70"
          stroke="rgba(255, 218, 190, 0.3)"
          strokeWidth="1.5"
          strokeDasharray="4 4"
        />
        {/* Animated flow pulse particle */}
        <circle r="3" fill="#EA7957" className="animate-flow-particle">
          <animateMotion
            path="M 90 70 C 135 70, 155 60, 200 60 C 245 60, 265 70, 310 70"
            dur="6s"
            repeatCount="indefinite"
          />
        </circle>
      </svg>

      {/* 3 Floating Frosted Glass Document Sheets */}
      <div className="relative z-10 w-full flex items-center justify-between px-6">
        {/* Doc 1 (Left - Regulations) */}
        <div className="w-[88px] h-[78px] bg-gradient-to-br from-[#42291C]/80 via-[#2A180F]/85 to-[#1E110A]/90 backdrop-blur-xl rounded-xl border border-[#FFDABE]/25 shadow-[0_8px_24px_rgba(0,0,0,0.4),inset_0_1px_0_rgba(255,240,230,0.20)] p-2.5 flex flex-col justify-between transform -rotate-3 transition-transform animate-float-slow">
          <div className="flex items-center gap-1.5">
            <div className="w-2 h-2 rounded-full bg-[#EA7957]/70" />
            <div className="h-1.5 w-10 bg-[#FFDABE]/25 rounded-full" />
          </div>
          <div className="space-y-1">
            <div className="h-1 w-full bg-[#FFDABE]/15 rounded" />
            <div className="h-1 w-4/5 bg-[#FFDABE]/15 rounded" />
            <div className="h-1 w-3/5 bg-[#FFDABE]/15 rounded" />
          </div>
          <span className="text-[8px] font-mono text-[#D4C2B8] tracking-tighter uppercase font-semibold">POL-2024</span>
        </div>

        {/* Center Target: Verification Point & Central Active Document */}
        <div className="relative flex flex-col items-center">
          <div className="w-[106px] h-[92px] bg-gradient-to-br from-[#4A2D1F]/90 via-[#321C12]/92 to-[#22130C]/95 backdrop-blur-2xl rounded-2xl border border-[#76C893]/50 shadow-[0_12px_32px_rgba(0,0,0,0.5),0_0_24px_rgba(118,200,147,0.25),inset_0_1px_0_rgba(255,240,230,0.25)] p-2.5 flex flex-col justify-between z-20 animate-verify-card">
            {/* Header with Verified Sage Indicator */}
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-1.5">
                <span className="w-2 h-2 rounded-full bg-[#76C893]" />
                <span className="text-[10px] font-bold text-[#FBF8F5] font-heading">Citation</span>
              </div>
              <div className="w-4 h-4 rounded-full bg-[#1E3324] border border-[#76C893]/60 flex items-center justify-center animate-pulse-sage">
                <Check className="w-2.5 h-2.5 text-[#76C893] stroke-[3]" />
              </div>
            </div>

            {/* Document Lines */}
            <div className="space-y-1">
              <div className="h-1.5 w-full bg-[#76C893]/30 rounded" />
              <div className="h-1 w-5/6 bg-[#FFDABE]/20 rounded" />
              <div className="h-1 w-2/3 bg-[#FFDABE]/20 rounded" />
            </div>

            {/* Verification Footer Stamp */}
            <div className="flex items-center justify-between pt-1 border-t border-[#FFDABE]/15">
              <span className="text-[8px] font-mono text-[#76C893] font-bold">100% GROUNDED</span>
              <Sparkles className="w-2.5 h-2.5 text-[#EA7957] animate-sparkle-coral" />
            </div>
          </div>
        </div>

        {/* Doc 3 (Right - Bylaws) */}
        <div className="w-[88px] h-[78px] bg-gradient-to-br from-[#42291C]/80 via-[#2A180F]/85 to-[#1E110A]/90 backdrop-blur-xl rounded-xl border border-[#FFDABE]/25 shadow-[0_8px_24px_rgba(0,0,0,0.4),inset_0_1px_0_rgba(255,240,230,0.20)] p-2.5 flex flex-col justify-between transform rotate-3 transition-transform animate-float-reverse">
          <div className="flex items-center gap-1.5">
            <div className="w-2 h-2 rounded-full bg-[#76C893]/70" />
            <div className="h-1.5 w-10 bg-[#FFDABE]/25 rounded-full" />
          </div>
          <div className="space-y-1">
            <div className="h-1 w-full bg-[#FFDABE]/15 rounded" />
            <div className="h-1 w-3/4 bg-[#FFDABE]/15 rounded" />
            <div className="h-1 w-1/2 bg-[#FFDABE]/15 rounded" />
          </div>
          <span className="text-[8px] font-mono text-[#D4C2B8] tracking-tighter uppercase font-semibold">BYLAW-08</span>
        </div>
      </div>

      {/* Concept Process Label */}
      <div className="mt-2.5 flex items-center gap-2 text-[9px] font-mono tracking-wider text-[#D4C2B8]/80 uppercase">
        <span>Documents</span>
        <span className="text-[#EA7957]">→</span>
        <span>Knowledge</span>
        <span className="text-[#76C893]">→</span>
        <span className="font-semibold text-[#76C893]">Verified Answer</span>
      </div>
    </div>
  );
};
