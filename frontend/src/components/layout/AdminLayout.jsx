import React, { useState } from 'react';
import { Outlet } from 'react-router-dom';
import { UniversalSidebar } from './UniversalSidebar';
import { AmbientBackground } from '../common/AmbientBackground';
import { useAuth } from '../../context/AuthContext';
import { Menu } from 'lucide-react';

export const AdminLayout = () => {
  const { user } = useAuth();
  const userKey = user?.id ? `_${user.id}` : '';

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
    <div className="min-h-screen bg-[#160E0A] text-[#FBF8F5] flex flex-col relative overflow-x-hidden font-sans">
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
        } flex flex-col flex-1 min-w-0 relative z-10 transition-[margin] duration-300 ease-in-out`}
      >
        {/* Mobile Header Bar */}
        <header className="lg:hidden h-14 bg-[#201510]/85 backdrop-blur-xl border-b border-[#FFDABE]/15 px-4 flex items-center justify-between sticky top-0 z-30 shadow-md">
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
              ADMIN
            </span>
          </div>
          <div className="w-6" />
        </header>

        {/* Main Content Canvas */}
        <main className="flex-1 p-3 sm:p-5 lg:p-6 lg:pr-7 min-h-screen relative">
          <div className="max-w-7xl mx-auto w-full">
            <Outlet />
          </div>
        </main>
      </div>
    </div>
  );
};
