import React, { useState } from 'react';
import { Link } from 'react-router-dom';
import {
  Zap,
  ArrowRight,
  ShieldCheck,
  User,
  Layers,
  Search,
  FileCheck2,
  ChevronRight,
  CheckCircle2,
  Menu,
  X,
  Files
} from 'lucide-react';
import { VerifiedKnowledgeFlow } from '../../components/morpheus/VerifiedKnowledgeFlow';
import { AmbientBackground } from '../../components/common/AmbientBackground';
import '../../styles/morpheus-tokens.css';

export const LandingPage = () => {
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);

  return (
    <div className="relative min-h-screen bg-[#160E0A] text-[#FBF8F5] selection:bg-[#EA7957]/30 selection:text-[#EA7957] overflow-x-hidden font-sans">
      {/* Flowing illuminated copper and amber ribbons background */}
      <AmbientBackground />

      {/* Main Content Wrapper */}
      <div className="relative z-10 max-w-7xl mx-auto px-4 sm:px-8 lg:px-12 py-3 sm:py-5">
        {/* ========================================================= */}
        {/* NAVIGATION — FLOATING WARM FROSTED GLASS BAR               */}
        {/* ========================================================= */}
        <header className="px-5 sm:px-7 py-3.5 sm:py-4 flex items-center justify-between rounded-[22px] bg-gradient-to-r from-[#2A180F]/70 via-[#20130D]/75 to-[#1A0E09]/80 backdrop-blur-2xl border border-[#FFDABE]/20 shadow-[0_8px_32px_-4px_rgba(0,0,0,0.45),inset_0_1px_0_rgba(255,235,220,0.18)]">
          {/* Left Brand Wordmark with Coral Underline & Version Pill */}
          <div className="flex flex-col">
            <div className="flex items-center gap-3">
              <Link to="/" className="text-xl sm:text-2xl font-extrabold tracking-[-0.035em] text-[#FBF8F5] font-heading hover:opacity-90 transition-opacity">
                MORPHEUS
              </Link>
              {/* Version Pill Badge: v2.4 */}
              <span className="px-2.5 py-0.5 rounded-full text-[10px] font-mono font-medium bg-[#35251E] text-[#EA7957] border border-[#EA7957]/30 shadow-xs">
                v2.4
              </span>
            </div>
            {/* Coral Decorative Underline */}
            <div className="w-8 sm:w-10 h-[3px] bg-[#EA7957] rounded-full mt-1" />
          </div>

          {/* Desktop Right Navigation */}
          <nav className="hidden md:flex items-center gap-7 text-xs font-mono font-semibold uppercase tracking-widest text-[#DCCAC0]">
            <a href="#features" className="hover:text-white transition-colors">
              Features
            </a>
            <a href="#technology" className="hover:text-white transition-colors">
              Technology
            </a>
            <Link to="/student/documents" className="hover:text-white transition-colors">
              Documents
            </Link>

            <div className="flex items-center gap-3 ml-3">
              <Link
                to="/login"
                className="px-4 py-2 rounded-xl border border-[#FFDABE]/20 hover:border-[#EA7957]/50 bg-white/[0.06] backdrop-blur-md text-[#FBF8F5] font-sans font-medium text-xs tracking-normal shadow-xs hover:bg-white/[0.1] transition-all"
              >
                Sign In
              </Link>
              <Link
                to="/register"
                className="px-5 py-2 rounded-xl bg-gradient-to-r from-[#EA7957] to-[#D46A48] hover:from-[#F58D68] hover:to-[#EA7957] text-white font-sans font-medium text-xs tracking-normal shadow-[0_4px_16px_rgba(234,121,87,0.35),inset_0_1px_0_rgba(255,255,255,0.25)] border border-white/20 transition-all cursor-pointer"
              >
                Join Now
              </Link>
            </div>
          </nav>

          {/* Mobile Hamburger Button */}
          <button
            onClick={() => setMobileMenuOpen(!mobileMenuOpen)}
            className="md:hidden p-2 rounded-xl border border-[#FFDABE]/18 bg-[#251710]/80 backdrop-blur-md text-[#FBF8F5] cursor-pointer"
            aria-label="Toggle navigation menu"
          >
            {mobileMenuOpen ? <X className="w-5 h-5" /> : <Menu className="w-5 h-5" />}
          </button>
        </header>

        {/* Mobile Navigation Drawer */}
        {mobileMenuOpen && (
          <div className="md:hidden py-4 px-6 bg-[#20140E]/95 backdrop-blur-2xl border border-[#FFDABE]/20 rounded-2xl shadow-2xl mt-3 flex flex-col gap-3 font-mono text-xs uppercase tracking-wider text-[#DCCAC0] z-50">
            <a 
              href="#features" 
              onClick={() => setMobileMenuOpen(false)}
              className="py-2 hover:text-[#FBF8F5]"
            >
              Features
            </a>
            <a 
              href="#technology" 
              onClick={() => setMobileMenuOpen(false)}
              className="py-2 hover:text-[#FBF8F5]"
            >
              Technology
            </a>
            <Link 
              to="/student/documents" 
              onClick={() => setMobileMenuOpen(false)}
              className="py-2 hover:text-[#FBF8F5]"
            >
              Documents
            </Link>
            <div className="pt-2 flex flex-col gap-2 font-sans tracking-normal border-t border-[#FFDABE]/12">
              <Link
                to="/login"
                onClick={() => setMobileMenuOpen(false)}
                className="w-full text-center py-2.5 rounded-xl border border-[#FFDABE]/20 bg-white/[0.06] text-[#FBF8F5] font-medium"
              >
                Sign In
              </Link>
              <Link
                to="/register"
                onClick={() => setMobileMenuOpen(false)}
                className="w-full text-center py-2.5 rounded-xl bg-gradient-to-r from-[#EA7957] to-[#D46A48] text-white font-medium shadow-[0_4px_16px_rgba(234,121,87,0.35)]"
              >
                Join Now
              </Link>
            </div>
          </div>
        )}

        {/* ========================================================= */}
        {/* HERO SECTION — WARM GLASSMORPHIC STYLING                  */}
        {/* ========================================================= */}
        <section className="pt-14 sm:pt-20 lg:pt-24 pb-16 sm:pb-24">
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-10 lg:gap-14 items-center">
            {/* Left Column (56% width: col-span-7) */}
            <div className="lg:col-span-7 space-y-6 sm:space-y-7">
              {/* Evidence-First Knowledge Architecture Badge */}
              <div className="inline-flex items-center gap-2 px-3.5 py-1.5 rounded-full bg-[#EA7957]/15 backdrop-blur-md border border-[#EA7957]/35 text-[11px] font-mono uppercase tracking-wider text-[#EA7957] shadow-xs">
                <Layers className="w-3.5 h-3.5 text-[#EA7957]" />
                <span className="font-semibold">Evidence-First Knowledge Architecture</span>
              </div>

              {/* Huge 3-Level Heading */}
              <div className="space-y-1">
                <h1 className="text-[3rem] sm:text-[4rem] lg:text-[4.6rem] font-extrabold tracking-[-0.04em] leading-[0.96] font-heading">
                  <span className="text-[#EA7957] block">MORPHEUS</span>
                  <span className="text-[#FBF8F5] block">INTELLIGENT CAMPUS</span>
                  <span className="text-[#FBF8F5] block">ASSISTANT</span>
                </h1>
              </div>

              {/* Supporting Copy with Verified Citations Highlight */}
              <p className="text-base sm:text-lg lg:text-xl text-[#DCCAC0] font-normal leading-relaxed max-w-xl">
                Instant, context-aware answers to college policies, attendance regulations, and academic bylaws — backed by{' '}
                <span className="text-[#76C893] font-semibold underline decoration-[#76C893]/60 decoration-[2px] underline-offset-4">
                  verified institutional citations.
                </span>
              </p>
            </div>

            {/* Right Column (44% width: col-span-5) */}
            <div className="lg:col-span-5 flex flex-col justify-center">
              {/* SPECIAL FEATURE: Verified Knowledge Flow Animation Above CTA */}
              <VerifiedKnowledgeFlow />

              {/* Action Buttons Box */}
              <div className="space-y-3.5 w-full max-w-[420px] mx-auto lg:mx-0">
                {/* Main Button: LAUNCH ASSISTANT */}
                <Link
                  to="/student/chat"
                  className="w-full px-6 py-4 rounded-2xl bg-gradient-to-r from-[#EA7957] via-[#E4704E] to-[#D46A48] hover:from-[#F58D68] hover:to-[#EA7957] text-white flex items-center justify-between font-sans shadow-[0_8px_28px_rgba(234,121,87,0.4),inset_0_1px_0_rgba(255,255,255,0.3)] border border-white/25 hover:-translate-y-0.5 transition-all group cursor-pointer"
                >
                  <div className="flex items-center gap-3">
                    <Zap className="w-4 h-4 text-white fill-white" />
                    <span className="text-sm font-bold tracking-wider uppercase font-mono">
                      Launch Assistant
                    </span>
                  </div>
                  <ArrowRight className="w-4 h-4 text-white group-hover:translate-x-1 transition-transform" />
                </Link>

                {/* Secondary Button Row: EXPLORE DOCUMENTS & PORTAL LOGIN */}
                <div className="grid grid-cols-2 gap-3">
                  <Link
                    to="/student/documents"
                    className="px-4 py-3.5 rounded-xl bg-gradient-to-br from-[#3D271C]/52 via-[#29170E]/60 to-[#1C1009]/68 backdrop-blur-xl border border-[#FFDABE]/22 hover:border-[#FFDABE]/40 text-[#FBF8F5] font-mono text-[11px] font-semibold uppercase tracking-wider flex items-center justify-center gap-2 shadow-[0_8px_20px_-4px_rgba(0,0,0,0.4),inset_0_1px_0_rgba(255,240,230,0.18)] hover:-translate-y-0.5 transition-all cursor-pointer"
                  >
                    <Files className="w-3.5 h-3.5 text-[#EA7957]" />
                    <span>Explore Documents</span>
                  </Link>

                  <Link
                    to="/login"
                    className="px-4 py-3.5 rounded-xl bg-gradient-to-br from-[#3D271C]/52 via-[#29170E]/60 to-[#1C1009]/68 backdrop-blur-xl border border-[#FFDABE]/22 hover:border-[#FFDABE]/40 text-[#FBF8F5] font-mono text-[11px] font-semibold uppercase tracking-wider flex items-center justify-center gap-2 shadow-[0_8px_20px_-4px_rgba(0,0,0,0.4),inset_0_1px_0_rgba(255,240,230,0.18)] hover:-translate-y-0.5 transition-all cursor-pointer"
                  >
                    <User className="w-3.5 h-3.5 text-[#EA7957]" />
                    <span>Portal Login</span>
                  </Link>
                </div>
              </div>
            </div>
          </div>
        </section>

        {/* ========================================================= */}
        {/* FEATURES SECTION: 01 // CORE SYSTEMS                      */}
        {/* ========================================================= */}
        <section id="features" className="py-20 sm:py-24 border-t border-[#FFDABE]/15">
          <div className="space-y-3.5 mb-14">
            <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-[#EA7957]/15 backdrop-blur-md border border-[#EA7957]/30 text-xs font-mono font-bold text-[#EA7957] tracking-widest uppercase shadow-xs">
              01 // Core Systems
            </div>
            <h2 className="text-3xl sm:text-4xl lg:text-5xl font-extrabold text-[#FBF8F5] font-heading tracking-tight">
              Ground-Truth Academic Intelligence
            </h2>
            <p className="text-[#DCCAC0] max-w-2xl text-base leading-relaxed">
              Built on hybrid vector retrieval and zero-hallucination protocols. Every answer cites official college regulations down to the specific page and paragraph.
            </p>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-3 gap-6 sm:gap-7">
            {/* Feature 1 */}
            <div className="p-7 sm:p-8 rounded-[24px] bg-gradient-to-br from-[#3E271C]/52 via-[#29170E]/60 to-[#1C1009]/68 backdrop-blur-2xl border border-[#FFDABE]/22 shadow-[0_12px_36px_-6px_rgba(0,0,0,0.5),inset_0_1px_0_rgba(255,240,230,0.20)] hover:border-[#FFDABE]/40 hover:shadow-[0_16px_44px_-6px_rgba(0,0,0,0.6),0_0_20px_rgba(234,121,87,0.15)] hover:-translate-y-1 transition-all duration-200 flex flex-col justify-between group">
              <div className="space-y-4">
                <div className="w-12 h-12 rounded-2xl bg-white/[0.08] backdrop-blur-md border border-[#FFDABE]/20 flex items-center justify-center text-[#EA7957] shadow-xs group-hover:scale-105 transition-transform">
                  <FileCheck2 className="w-6 h-6 text-[#EA7957]" />
                </div>
                <h3 className="text-xl font-bold text-[#FBF8F5] font-heading group-hover:text-white transition-colors">
                  Verified Institutional Citations
                </h3>
                <p className="text-sm text-[#DCCAC0] leading-relaxed">
                  Direct hyperlinks to official circulars, handbook clauses, and syndicate bylaws so students can cross-verify any response instantly.
                </p>
              </div>
              <div className="mt-8 pt-4 border-t border-[#FFDABE]/12 flex items-center justify-between text-xs font-mono text-[#EA7957]">
                <span className="font-semibold">CONFIDENCE: 99.4%</span>
                <span className="w-2.5 h-2.5 rounded-full bg-[#76C893] shadow-[0_0_8px_rgba(118,200,147,0.5)]" />
              </div>
            </div>

            {/* Feature 2 */}
            <div className="p-7 sm:p-8 rounded-[24px] bg-gradient-to-br from-[#3E271C]/52 via-[#29170E]/60 to-[#1C1009]/68 backdrop-blur-2xl border border-[#FFDABE]/22 shadow-[0_12px_36px_-6px_rgba(0,0,0,0.5),inset_0_1px_0_rgba(255,240,230,0.20)] hover:border-[#FFDABE]/40 hover:shadow-[0_16px_44px_-6px_rgba(0,0,0,0.6),0_0_20px_rgba(118,200,147,0.15)] hover:-translate-y-1 transition-all duration-200 flex flex-col justify-between group">
              <div className="space-y-4">
                <div className="w-12 h-12 rounded-2xl bg-white/[0.08] backdrop-blur-md border border-[#FFDABE]/20 flex items-center justify-center text-[#76C893] shadow-xs group-hover:scale-105 transition-transform">
                  <ShieldCheck className="w-6 h-6 text-[#76C893]" />
                </div>
                <h3 className="text-xl font-bold text-[#FBF8F5] font-heading group-hover:text-white transition-colors">
                  Zero Hallucination Protocol
                </h3>
                <p className="text-sm text-[#DCCAC0] leading-relaxed">
                  Strict rejection threshold: if an answer is not backed by verifiable institutional documents, Morpheus acknowledges the gap and notifies academic admins.
                </p>
              </div>
              <div className="mt-8 pt-4 border-t border-[#FFDABE]/12 flex items-center justify-between text-xs font-mono text-[#76C893]">
                <span className="font-semibold">STRICT EVIDENCE</span>
                <span className="w-2.5 h-2.5 rounded-full bg-[#EA7957] shadow-[0_0_8px_rgba(234,121,87,0.5)]" />
              </div>
            </div>

            {/* Feature 3 */}
            <div className="p-7 sm:p-8 rounded-[24px] bg-gradient-to-br from-[#3E271C]/52 via-[#29170E]/60 to-[#1C1009]/68 backdrop-blur-2xl border border-[#FFDABE]/22 shadow-[0_12px_36px_-6px_rgba(0,0,0,0.5),inset_0_1px_0_rgba(255,240,230,0.20)] hover:border-[#FFDABE]/40 hover:shadow-[0_16px_44px_-6px_rgba(0,0,0,0.6),0_0_20px_rgba(96,165,250,0.15)] hover:-translate-y-1 transition-all duration-200 flex flex-col justify-between group">
              <div className="space-y-4">
                <div className="w-12 h-12 rounded-2xl bg-white/[0.08] backdrop-blur-md border border-[#FFDABE]/20 flex items-center justify-center text-[#60A5FA] shadow-xs group-hover:scale-105 transition-transform">
                  <Search className="w-6 h-6 text-[#60A5FA]" />
                </div>
                <h3 className="text-xl font-bold text-[#FBF8F5] font-heading group-hover:text-white transition-colors">
                  Multilingual Academic Assistant
                </h3>
                <p className="text-sm text-[#DCCAC0] leading-relaxed">
                  Seamlessly queries in English, Hindi, and Punjabi with context-aware simplification for complex university regulatory phrasing.
                </p>
              </div>
              <div className="mt-8 pt-4 border-t border-[#FFDABE]/12 flex items-center justify-between text-xs font-mono text-[#60A5FA]">
                <span className="font-semibold">3 LANGUAGES READY</span>
                <span className="w-2.5 h-2.5 rounded-full bg-[#60A5FA] shadow-[0_0_8px_rgba(96,165,250,0.5)]" />
              </div>
            </div>
          </div>
        </section>

        {/* ========================================================= */}
        {/* TECHNOLOGY / ARCHITECTURE: 02 // PIPELINE                 */}
        {/* ========================================================= */}
        <section id="technology" className="py-20 sm:py-24 border-t border-[#FFDABE]/15">
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-12 items-center">
            <div className="lg:col-span-5 space-y-5">
              <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-[#EA7957]/15 backdrop-blur-md border border-[#EA7957]/30 text-xs font-mono font-bold text-[#EA7957] tracking-widest uppercase shadow-xs">
                02 // Architecture
              </div>
              <h2 className="text-3xl sm:text-4xl font-extrabold text-[#FBF8F5] font-heading tracking-tight">
                Deterministic RAG Vector Pipeline
              </h2>
              <p className="text-[#DCCAC0] text-sm sm:text-base leading-relaxed">
                Documents undergo OCR parsing, recursive chunking with 120-token overlap, and embedding via high-density vector representations. Only top-ranked chunks above the confidence threshold are synthesized.
              </p>

              <div className="pt-2 space-y-3 text-xs font-mono text-[#DCCAC0]">
                <div className="flex items-center gap-2.5">
                  <CheckCircle2 className="w-4 h-4 text-[#76C893]" />
                  <span>EMBEDDING MODEL: BAAI/bge-small-en-v1.5</span>
                </div>
                <div className="flex items-center gap-2.5">
                  <CheckCircle2 className="w-4 h-4 text-[#76C893]" />
                  <span>SIMILARITY METRIC: Cosine Distance &gt; 0.72</span>
                </div>
                <div className="flex items-center gap-2.5">
                  <CheckCircle2 className="w-4 h-4 text-[#76C893]" />
                  <span>SECURITY ENCLAVE: Departmental RBAC Isolated</span>
                </div>
              </div>
            </div>

            <div className="lg:col-span-7">
              <div className="p-7 sm:p-9 rounded-[24px] bg-gradient-to-br from-[#3E271C]/52 via-[#29170E]/60 to-[#1C1009]/68 backdrop-blur-2xl border border-[#FFDABE]/22 shadow-[0_16px_44px_-8px_rgba(0,0,0,0.55),inset_0_1px_0_rgba(255,240,230,0.20)] space-y-6">
                <div className="flex items-center justify-between pb-4 border-b border-[#FFDABE]/12">
                  <span className="text-xs font-mono font-bold uppercase text-[#FBF8F5] tracking-wider">
                    Execution Trace // Sample Query
                  </span>
                  <span className="text-[10px] font-mono px-2.5 py-0.5 rounded-full bg-[#76C893]/20 text-[#76C893] border border-[#76C893]/40 font-bold shadow-xs">
                    GROUNDED
                  </span>
                </div>

                <div className="space-y-4 text-xs font-mono">
                  <div className="p-4 rounded-xl bg-[#160D08]/85 backdrop-blur-md border border-[#FFDABE]/16 shadow-inner">
                    <span className="text-[#EA7957] font-bold">STUDENT QUERY:</span>
                    <p className="text-[#FBF8F5] mt-1.5 font-sans text-sm font-medium leading-relaxed">
                      "What is the minimum attendance requirement to appear for the 6th-semester final exams?"
                    </p>
                  </div>

                  <div className="p-4 rounded-xl bg-[#18261C]/80 backdrop-blur-md border border-[#76C893]/35 shadow-inner">
                    <span className="text-[#76C893] font-bold">VERIFIED EXTRACT // ATTENDANCE_POLICY_2024.PDF (P. 14, SEC 3.2):</span>
                    <p className="text-[#FBF8F5] mt-1.5 font-sans text-sm leading-relaxed">
                      "Students must maintain an aggregate attendance of at least 75% in all lectures and practicals. A relaxation of up to 10% may be granted by the Academic Dean exclusively upon medical grounds with official board certification."
                    </p>
                  </div>
                </div>

                <div className="flex items-center justify-between text-xs text-[#DCCAC0] pt-1">
                  <span className="font-mono">Retrieval Latency: 22ms</span>
                  <Link
                    to="/student/chat"
                    className="inline-flex items-center gap-1.5 text-[#EA7957] font-bold hover:underline group"
                  >
                    <span>Test query live</span>
                    <ChevronRight className="w-3.5 h-3.5 group-hover:translate-x-0.5 transition-transform" />
                  </Link>
                </div>
              </div>
            </div>
          </div>
        </section>

        {/* ========================================================= */}
        {/* FOOTER                                                    */}
        {/* ========================================================= */}
        <footer className="py-12 border-t border-[#FFDABE]/15 flex flex-col sm:flex-row items-center justify-between gap-6 text-xs text-[#DCCAC0]">
          <div className="flex items-center gap-3">
            <span className="font-extrabold text-base text-[#FBF8F5] font-heading">MORPHEUS</span>
            <div className="w-1.5 h-1.5 rounded-full bg-[#EA7957]" />
            <span>Intelligent Campus Assistant</span>
          </div>

          <div className="flex items-center gap-6 font-mono text-[11px] uppercase tracking-wider">
            <Link to="/student" className="hover:text-white transition-colors">Student Portal</Link>
            <Link to="/admin" className="hover:text-white transition-colors">Admin Console</Link>
            <Link to="/login" className="hover:text-white transition-colors">Sign In</Link>
          </div>

          <div className="text-[11px] text-[#A89284]">
            © 2026 Morpheus Knowledge Systems. All rights reserved.
          </div>
        </footer>
      </div>
    </div>
  );
};
