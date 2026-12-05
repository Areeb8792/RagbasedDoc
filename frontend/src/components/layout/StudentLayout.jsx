import React, { useState } from 'react';
import { Outlet, useLocation } from 'react-router-dom';
import { UniversalSidebar } from './UniversalSidebar';
import { AmbientBackground } from '../common/AmbientBackground';
import { useAuth } from '../../context/AuthContext';
import { Menu } from 'lucide-react';

export const StudentLayout = () => {
  const { user } = useAuth();
  const location = useLocation();
  const userKey = user?.id ? `_${user.id}` : '';
  const isChatRoute = location.pathname.includes('/student/chat') || location.pathname === '/student';

  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [isCollapsed, setIsCollapsed] = useState(() => {
    try {
      const uVal = localStorage.getItem(`morpheus_universal_sidebar_collapsed${userKey}`);
      if (uVal !== null) return uVal === 'true';
      return localStorage.getItem('morpheus_universal_sidebar_collapsed') === 'true';
    } catch {
      return false;
    }
  });

  const toggleCollapse = () => {
    setIsCollapsed((prev) => {
      const next = !prev;
      try {
        localStorage.setItem(`morpheus_universal_sidebar_collapsed${userKey}`, String(next));
        localStorage.setItem('morpheus_universal_sidebar_collapsed', String(next));
      } catch {}
      return next;
    });
  };

  return (
    <div className="h-screen bg-[#160E0A] text-[#FBF8F5] flex flex-col relative overflow-hidden font-sans">
      {/* Ambient background with flowing illuminated copper ribbons */}
      <AmbientBackground />

      {/* Persistent Floating Left Universal Sidebar */}
      <UniversalSidebar
        isOpen={sidebarOpen}
        onClose={() => setSidebarOpen(false)}
        isCollapsed={isCollapsed}
        onToggleCollapse={toggleCollapse}
      />

      {/* Main Content Area */}
      <div
        className={`${
          isCollapsed ? 'lg:ml-[88px]' : 'lg:ml-[276px]'
        } flex flex-col flex-1 h-full min-w-0 min-h-0 relative z-10 transition-[margin] duration-300 ease-in-out overflow-hidden`}
      >
        {/* Mobile Header Bar with glassmorphic styling */}
        <header className="lg:hidden h-14 bg-[#201510]/85 backdrop-blur-xl border-b border-[#FFDABE]/15 px-4 flex items-center justify-between shrink-0 z-30 shadow-md">
          <button
            onClick={() => setSidebarOpen(true)}
            className="p-1.5 rounded-lg text-[#DCCAC0] hover:text-[#FBF8F5] hover:bg-[#33231B] cursor-pointer"
            aria-label="Open universal navigation"
          >
            <Menu className="w-5 h-5" />
          </button>
          <div className="flex items-center gap-2">
            <span className="font-extrabold text-sm tracking-tight text-[#FBF8F5] font-heading">
              MORPHEUS
            </span>
            <span className="px-1.5 py-0.5 rounded-full text-[9px] font-mono font-medium bg-[#35251E] text-[#EA7957] border border-[#EA7957]/30">
              v2.4
            </span>
          </div>
          <div className="w-6" />
        </header>

        {/* Main Content Canvas */}
        <main
          className={`flex-1 relative ${
            isChatRoute
              ? 'p-3 sm:p-4 lg:p-4 lg:pr-5 flex flex-col min-h-0 overflow-hidden'
              : 'p-3 sm:p-5 lg:p-5 lg:pr-6 overflow-y-auto'
          }`}
        >
          <div
            className={`w-full ${
              isChatRoute ? 'flex-1 flex flex-col min-h-0 h-full max-w-[1600px] mx-auto' : 'max-w-7xl mx-auto'
            }`}
          >
            <Outlet />
          </div>
        </main>
      </div>
    </div>
  );
};
