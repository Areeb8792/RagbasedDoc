import React, { useState, useEffect, useRef, useCallback } from 'react';
import { useLocation, useSearchParams, useNavigate } from 'react-router-dom';
import SafeMarkdown from '../../components/common/SafeMarkdown';
import { chatService } from '../../services/chatService';
import { documentIntelligenceService } from '../../services/documentIntelligenceService';
import { SourceExplorerModal } from '../../components/chat/SourceExplorerModal';
import { SimplifyModal } from '../../components/chat/SimplifyModal';
import { FeedbackModal } from '../../components/chat/FeedbackModal';
import { useAuth } from '../../context/AuthContext';
import { ChatHistorySidebar } from '../../components/chat/ChatHistorySidebar';
import {
  Sparkles,
  Send,
  Plus,
  Trash2,
  Download,
  Mic,
  MicOff,
  Copy,
  Bookmark,
  BookmarkCheck,
  FileCheck2,
  AlertCircle,
  Loader2,
  Zap,
  Layers,
  FileText,
  Folder,
  X,
  GraduationCap,
  BarChart3,
  Bed,
  History,
  ChevronDown,
  Check,
  File,
  CheckCircle2,
  RefreshCw,
} from 'lucide-react';
import toast from 'react-hot-toast';

export const ChatPage = () => {
  const [searchParams, setSearchParams] = useSearchParams();
  const location = useLocation();
  const navigate = useNavigate();

  const [conversations, setConversations] = useState([]);
  const [currentConversationId, setCurrentConversationId] = useState(null);
  const [messages, setMessages] = useState([]);
  const [inputQuery, setInputQuery] = useState('');
  const [selectedCategory, setSelectedCategory] = useState('');
  const [loading, setLoading] = useState(false);
  const [isListening, setIsListening] = useState(false);

  const { user } = useAuth();
  const userKey = user?.id ? `_${user.id}` : '';

  // Independent Chat History Sidebar state (isolated per user on shared devices)
  const [historyCollapsed, setHistoryCollapsed] = useState(() => {
    try {
      const uVal = localStorage.getItem(`morpheus_chat_history_collapsed${userKey}`);
      if (uVal !== null) return uVal === 'true';
      return localStorage.getItem('morpheus_chat_history_collapsed') === 'true';
    } catch {
      return false;
    }
  });
  const [mobileHistoryOpen, setMobileHistoryOpen] = useState(false);

  const toggleHistoryCollapse = () => {
    setHistoryCollapsed((prev) => {
      const next = !prev;
      try {
        localStorage.setItem(`morpheus_chat_history_collapsed${userKey}`, String(next));
        localStorage.setItem('morpheus_chat_history_collapsed', String(next));
      } catch {}
      return next;
    });
  };

  // Knowledge Context: Folder & File Selection (Modes 1, 2, 3)
  const [folders, setFolders] = useState([]);
  const [selectedFolder, setSelectedFolder] = useState(null);
  const [selectedFile, setSelectedFile] = useState(null);
  const [folderDocuments, setFolderDocuments] = useState([]);
  const [isFolderPickerOpen, setIsFolderPickerOpen] = useState(false);

  // Modals state
  const [activeCitation, setActiveCitation] = useState(null);
  const [simplifyTargetId, setSimplifyTargetId] = useState(null);
  const [feedbackTarget, setFeedbackTarget] = useState(null);

  const messagesEndRef = useRef(null);
  const textareaRef = useRef(null);
  const abortControllerRef = useRef(null);
  const activeConvIdRef = useRef(null);
  const initialQuestionRef = useRef(null);
  const initialQuestionSentRef = useRef(false);

  const scrollToBottom = () => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  };

  useEffect(() => {
    scrollToBottom();
  }, [messages, loading]);

  const loadConversation = useCallback(async (conversationId) => {
    try {
      setLoading(true);
      activeConvIdRef.current = conversationId;
      setCurrentConversationId(conversationId);
      setSearchParams({ id: conversationId });
      const detail = await chatService.getConversationDetail(conversationId);
      setMessages(detail.messages || []);
      if (detail.collection) {
        setSelectedFolder(detail.collection);
      } else {
        setSelectedFolder(null);
      }
      if (detail.document) {
        setSelectedFile(detail.document);
      } else {
        setSelectedFile(null);
      }
    } catch {
      toast.error('Could not load session messages.');
    } finally {
      setLoading(false);
    }
  }, [setSearchParams]);

  // Load conversations on mount or explicit URL id change (skip mid-stream)
  useEffect(() => {
    const fetchConversations = async () => {
      try {
        if (abortControllerRef.current) {
          return;
        }
        const paramId = searchParams.get('id');
        if (paramId && paramId === activeConvIdRef.current) {
          return;
        }
        const data = await chatService.getConversations();
        const convList = data.results || data || [];
        setConversations(convList);

        if (paramId) {
          loadConversation(paramId);
        } else if (location.state?.initialQuestion && !initialQuestionSentRef.current) {
          initialQuestionSentRef.current = true;
          initialQuestionRef.current = location.state.initialQuestion;
        } else if (convList.length > 0 && !activeConvIdRef.current) {
          loadConversation(convList[0].id);
        }
      } catch (err) {
        console.error('Failed to load chat history:', err);
      }
    };

    fetchConversations();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchParams]);

  // Load folders & detect route state or URL pinned folder/file
  useEffect(() => {
    const fetchFolders = async () => {
      try {
        const data = await documentIntelligenceService.getCollections();
        const list = data.results || data || [];
        setFolders(list);

        // Check route state (e.g. navigating from FolderDetailsPage or Dashboard)
        if (location.state?.pinnedCollection) {
          setSelectedFolder(location.state.pinnedCollection);
          toast(`Knowledge Scope: Folder "${location.state.pinnedCollection.name}"`, { icon: '📁' });
        }
        if (location.state?.pinnedDocument) {
          setSelectedFile(location.state.pinnedDocument);
          toast(`Knowledge Scope: File "${location.state.pinnedDocument.title}"`, { icon: '📄' });
        }
      } catch (e) {
        console.error('Failed to load folders:', e);
      }
    };
    fetchFolders();

    const docId = searchParams.get('document_id');
    const docTitle = searchParams.get('document_title');
    if (docId) {
      setSelectedFile({ id: docId, title: docTitle ? decodeURIComponent(docTitle) : 'Document' });
      toast(`Pinned Document: ${docTitle ? decodeURIComponent(docTitle) : 'Document'}`, { icon: '📄' });
    }

    const colId = searchParams.get('collection_id');
    const colName = searchParams.get('collection_name');
    if (colId) {
      setSelectedFolder({ id: colId, name: colName ? decodeURIComponent(colName) : 'Folder' });
      toast(`Pinned Folder: ${colName ? decodeURIComponent(colName) : 'Folder'}`, { icon: '📁' });
    }
  }, [searchParams, location.state]);

  // When selectedFolder changes, fetch documents inside that folder
  useEffect(() => {
    if (selectedFolder?.id) {
      documentIntelligenceService
        .getPersonalDocuments({ collection_id: selectedFolder.id })
        .then((data) => setFolderDocuments(data.results || data || []))
        .catch(() => setFolderDocuments([]));
    } else {
      setFolderDocuments([]);
    }
  }, [selectedFolder?.id]);

  const handleNewConversation = async () => {
    try {
      const newConv = await chatService.createConversation('New Academic Inquiry');
      setConversations([newConv, ...conversations]);
      activeConvIdRef.current = newConv.id;
      setCurrentConversationId(newConv.id);
      setMessages([]);
      setSearchParams({ id: newConv.id });
      toast.success('Started new inquiry.');
    } catch {
      toast.error('Failed to initialize new conversation.');
    }
  };

  const handleDeleteConversation = async (conversationId, e) => {
    if (e && e.stopPropagation) e.stopPropagation();
    if (!window.confirm('Delete this inquiry history?')) return;

    try {
      await chatService.deleteConversation(conversationId);
      const remaining = conversations.filter((c) => c.id !== conversationId);
      setConversations(remaining);
      if (currentConversationId === conversationId) {
        if (remaining.length > 0) {
          loadConversation(remaining[0].id);
        } else {
          setCurrentConversationId(null);
          setMessages([]);
          setSearchParams({});
        }
      }
      toast.success('Inquiry removed.');
    } catch (err) {
      toast.error('Failed to remove inquiry.');
    }
  };

  const handleRenameConversation = async (conversationId, newTitle) => {
    if (!newTitle.trim()) return;
    try {
      await chatService.updateConversation(conversationId, { title: newTitle.trim() });
      setConversations((prev) =>
        prev.map((c) => (c.id === conversationId ? { ...c, title: newTitle.trim() } : c))
      );
      toast.success('Conversation renamed.');
    } catch (err) {
      toast.error('Failed to rename conversation.');
    }
  };

  const handleStopGeneration = () => {
    if (abortControllerRef.current) {
      abortControllerRef.current.abort();
      abortControllerRef.current = null;
      setLoading(false);
      toast('Generation stopped.');
    }
  };

  const handleSendQuestion = async (customQuery = null) => {
    const query = (customQuery || inputQuery).trim();
    if (!query || loading) return;

    const tempUserMsg = {
      id: `temp-${Date.now()}`,
      role: 'user',
      content: query,
      created_at: new Date().toISOString(),
    };

    let scopeParam = 'all';
    let docIdParam = null;
    let colIdParam = null;
    let activeContextLabel = 'Searching across all your documents';

    if (selectedFile) {
      scopeParam = 'document';
      docIdParam = selectedFile.id;
      colIdParam = selectedFolder ? selectedFolder.id : null;
      activeContextLabel = `Searching in: ${selectedFile.title || selectedFile.original_filename}`;
    } else if (selectedFolder) {
      scopeParam = 'collection';
      colIdParam = selectedFolder.id;
      docIdParam = null;
      activeContextLabel = `Searching in: ${selectedFolder.name}`;
    } else {
      scopeParam = 'all';
      docIdParam = null;
      colIdParam = null;
      activeContextLabel = 'Searching across all your documents';
    }

    const streamAssistantId = `asst-stream-${Date.now()}`;
    const streamingPlaceholder = {
      id: streamAssistantId,
      role: 'assistant',
      content: '',
      citations: [],
      follow_up_suggestions: [],
      insufficient_evidence: false,
      evidence_status: 'loading',
      response_time_ms: 0,
      is_saved: false,
      is_streaming: true,
      status_stage: 'Searching documents...',
      context_label: activeContextLabel,
      created_at: new Date().toISOString(),
    };

    setMessages((prev) => [...prev, tempUserMsg, streamingPlaceholder]);
    setInputQuery('');
    setLoading(true);

    abortControllerRef.current = new AbortController();
    let streamedContent = '';
    let streamCompleted = false;

    try {
      await chatService.askQuestionStream(
        {
          query: query,
          conversation_id: currentConversationId,
          scope: scopeParam,
          document_id: docIdParam,
          collection_id: colIdParam,
        },
        async (event) => {
          if (event.event === 'connected') {
            if (!currentConversationId && event.conversation_id) {
              activeConvIdRef.current = event.conversation_id;
              setCurrentConversationId(event.conversation_id);
              setSearchParams({ id: event.conversation_id });
            }
          } else if (event.event === 'status') {
            setMessages((prev) =>
              prev.map((m) =>
                m.id === streamAssistantId ? { ...m, status_stage: event.stage } : m
              )
            );
          } else if (event.event === 'token') {
            streamedContent += event.delta;
            setMessages((prev) =>
              prev.map((m) =>
                m.id === streamAssistantId
                  ? {
                      ...m,
                      content: streamedContent,
                      status_stage: null,
                    }
                  : m
              )
            );
          } else if (event.event === 'complete') {
            streamCompleted = true;
            const rawMsg = event.message || {};
            const finalContent =
              (rawMsg.content || event.answer || streamedContent || '').trim() ||
              (event.insufficient_evidence
                ? "I couldn't find relevant information in your uploaded documents for this question."
                : 'No response content could be generated.');

            setMessages((prev) =>
              prev.map((m) =>
                m.id === streamAssistantId
                  ? {
                      ...m,
                      id: rawMsg.id || event.message_id || m.id,
                      content: finalContent,
                      citations: rawMsg.citations || event.citations || [],
                      follow_up_suggestions:
                        rawMsg.follow_up_suggestions || event.follow_up_suggestions || [],
                      insufficient_evidence: event.insufficient_evidence ?? false,
                      evidence_status: event.evidence_status || 'fully_supported',
                      response_time_ms: rawMsg.response_time_ms || event.response_time_ms || 0,
                      is_saved: rawMsg.is_saved || false,
                      is_streaming: false,
                      status_stage: null,
                    }
                  : m
              )
            );

            if (!currentConversationId && event.conversation_id) {
              activeConvIdRef.current = event.conversation_id;
              setCurrentConversationId(event.conversation_id);
              setSearchParams({ id: event.conversation_id });
            }
            chatService.getConversations().then((res) => {
              setConversations(res.results || res || []);
            });
          } else if (event.event === 'error') {
            throw new Error(event.error || 'Streaming error');
          }
        },
        {},
        abortControllerRef.current.signal
      );
    } catch (streamErr) {
      if (streamErr.name === 'AbortError') {
        setMessages((prev) =>
          prev.map((m) =>
            m.id === streamAssistantId
              ? {
                  ...m,
                  is_streaming: false,
                  status_stage: null,
                  content: streamedContent || '[Generation stopped by user]',
                }
              : m
          )
        );
        return;
      }

      console.warn('[CHAT] Streaming failed or unsupported, falling back to non-streaming:', streamErr);

      if (!streamCompleted) {
        try {
          const response = await chatService.askQuestion({
            query: query,
            conversation_id: currentConversationId,
            scope: scopeParam,
            document_id: docIdParam,
            collection_id: colIdParam,
          });

          const rawMsg = response.message || {};
          const answerContent =
            (rawMsg.content || response.answer || response.content || '').trim() ||
            (response.insufficient_evidence
              ? "I couldn't find relevant information in your uploaded documents for this question."
              : 'No response content could be generated.');

          setMessages((prev) =>
            prev.map((m) =>
              m.id === streamAssistantId
                ? {
                    ...m,
                    id: rawMsg.id || response.message_id || m.id,
                    content: answerContent,
                    citations: rawMsg.citations || response.citations || [],
                    follow_up_suggestions:
                      rawMsg.follow_up_suggestions || response.follow_up_suggestions || [],
                    insufficient_evidence: response.insufficient_evidence ?? false,
                    evidence_status: response.evidence_status || 'fully_supported',
                    response_time_ms: rawMsg.response_time_ms || response.response_time_ms || 0,
                    is_saved: rawMsg.is_saved || false,
                    is_streaming: false,
                    status_stage: null,
                  }
                : m
            )
          );

          if (!currentConversationId && response.conversation_id) {
            setCurrentConversationId(response.conversation_id);
            setSearchParams({ id: response.conversation_id });
          }
          chatService.getConversations().then((res) => {
            setConversations(res.results || res || []);
          });
        } catch (fallbackErr) {
          console.error('AI response error:', fallbackErr);
          setMessages((prev) =>
            prev.map((m) =>
              m.id === streamAssistantId
                ? {
                    ...m,
                    content: 'Failed to retrieve answer. Please try asking again.',
                    is_streaming: false,
                    status_stage: null,
                    insufficient_evidence: true,
                  }
                : m
            )
          );
          toast.error(fallbackErr.message || 'Failed to retrieve answer.');
        }
      }
    } finally {
      setLoading(false);
      abortControllerRef.current = null;
    }
  };

  useEffect(() => {
    if (initialQuestionRef.current && !loading) {
      const pendingQuestion = initialQuestionRef.current;
      initialQuestionRef.current = null;
      handleSendQuestion(pendingQuestion);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [conversations]);

  const handleCopyMessage = (text) => {
    navigator.clipboard.writeText(text);
    toast.success('Response copied to clipboard.');
  };

  const handleToggleBookmark = async (msg) => {
    try {
      if (msg.is_saved && msg.saved_answer_id) {
        await chatService.removeSavedAnswer(msg.saved_answer_id);
        msg.is_saved = false;
        msg.saved_answer_id = null;
        toast.success('Bookmark removed.');
        setMessages([...messages]);
      } else {
        const saved = await chatService.saveAnswer({
          message_id: msg.id,
          question: messages.find((m) => m.role === 'user')?.content || 'Inquiry',
          answer: msg.content,
          citations: msg.citations || [],
        });
        msg.is_saved = true;
        msg.saved_answer_id = saved.id;
        toast.success('Answer saved to bookmarks.');
        setMessages([...messages]);
      }
    } catch (err) {
      toast.error('Failed to update bookmark.');
    }
  };

  const handleToggleVoice = () => {
    if (!('webkitSpeechRecognition' in window) && !('SpeechRecognition' in window)) {
      toast.error('Speech recognition is not supported in this browser.');
      return;
    }

    if (isListening) {
      setIsListening(false);
      return;
    }

    const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    const recognition = new SpeechRecognition();
    recognition.lang = 'en-US';
    recognition.interimResults = false;

    recognition.onstart = () => {
      setIsListening(true);
      toast('Listening... Speak your question.', { icon: '🎙️' });
    };

    recognition.onresult = (event) => {
      const transcript = event.results[0][0].transcript;
      setInputQuery((prev) => (prev ? `${prev} ${transcript}` : transcript));
      setIsListening(false);
    };

    recognition.onerror = () => {
      setIsListening(false);
      toast.error('Voice input error. Please type your query.');
    };

    recognition.onend = () => {
      setIsListening(false);
    };

    recognition.start();
  };

  return (
    <div className="h-full flex flex-col min-h-0 overflow-hidden gap-2.5">
      {/* Top Header matching Reference Design (Status badge removed as requested) */}
      <div className="flex items-center justify-between gap-3 shrink-0 pt-0.5">
        <div>
          <h1 className="text-xl sm:text-2xl font-extrabold tracking-tight text-[#FBF8F5] font-heading">
            Assistant Chat
          </h1>
        </div>

        {/* Action Buttons: Mobile History Toggle + New Inquiry */}
        <div className="flex items-center gap-2">
          {/* Mobile History Drawer Button (< lg) */}
          <button
            type="button"
            onClick={() => setMobileHistoryOpen(true)}
            className="lg:hidden px-3 py-2 rounded-lg bg-[#2E1E17]/75 backdrop-blur-md hover:bg-[#3D2C22]/90 border border-[#E7DAD1]/12 text-[#D4C2B8] hover:text-white text-xs font-mono font-semibold uppercase tracking-wider flex items-center gap-1.5 cursor-pointer shadow-xs transition-all"
            aria-label="Open conversation history"
          >
            <History className="w-3.5 h-3.5 text-[#EA7957]" />
            <span>History</span>
          </button>

          {/* + NEW INQUIRY button */}
          <button
            onClick={handleNewConversation}
            className="px-3.5 py-2 rounded-xl bg-gradient-to-r from-[#EA7957] to-[#D46A48] hover:from-[#F58D68] hover:to-[#EA7957] text-white text-xs font-mono font-bold uppercase tracking-wider flex items-center gap-1.5 shadow-[0_4px_16px_rgba(234,121,87,0.35),inset_0_1px_0_rgba(255,255,255,0.3)] border border-white/25 transition-all cursor-pointer"
          >
            <Plus className="w-3.5 h-3.5" />
            <span>+ NEW INQUIRY</span>
          </button>
        </div>
      </div>

      {/* THREE-COLUMN DESKTOP LAYOUT (Universal Nav + History Sidebar + Chat Workspace) */}
      <div className="flex-1 min-h-0 flex gap-3 relative overflow-hidden">
        {/* SIDEBAR 2: Dedicated AI Assistant Conversation History Sidebar */}
        <ChatHistorySidebar
          conversations={conversations}
          currentConversationId={currentConversationId}
          onSelectConversation={loadConversation}
          onNewConversation={handleNewConversation}
          onDeleteConversation={handleDeleteConversation}
          onRenameConversation={handleRenameConversation}
          isCollapsed={historyCollapsed}
          onToggleCollapse={toggleHistoryCollapse}
          isMobileOpen={mobileHistoryOpen}
          onCloseMobile={() => setMobileHistoryOpen(false)}
        />

        {/* CENTRAL CHAT WORKSPACE (Static in place; only inner messages area scrolls) */}
        <div className="flex-1 min-w-0 min-h-0 bg-gradient-to-b from-[#342118]/70 via-[#24150F]/76 to-[#1A0E09]/82 backdrop-blur-2xl border border-[#FFDABE]/22 rounded-[22px] flex flex-col justify-between overflow-hidden shadow-[0_16px_40px_-8px_rgba(0,0,0,0.5),inset_0_1px_0_rgba(255,235,220,0.18)] transition-all duration-200">
          {/* Main Feed: Welcome State OR Messages Stream */}
          <div className="flex-1 min-h-0 overflow-y-auto p-4 sm:p-6 lg:p-8">
            {messages.length === 0 ? (
              /* AUTHORITATIVE WELCOME STATE */
              <div className="min-h-full flex flex-col items-center justify-center text-center max-w-3xl mx-auto py-3 sm:py-5 my-auto">
                {/* Central Lightning Squircle */}
                <div className="w-12 h-12 sm:w-14 sm:h-14 rounded-2xl bg-[#FCE4DA]/90 backdrop-blur-md border border-[#EA7957]/40 flex items-center justify-center text-[#EA7957] shadow-sm mb-2.5">
                  <Zap className="w-6 h-6 sm:w-7 sm:h-7 text-[#EA7957]" />
                </div>

                {/* Welcome Heading */}
                <h2 className="text-xl sm:text-2xl lg:text-3xl font-extrabold text-[#FBF8F5] font-heading tracking-tight">
                  Morpheus AI Assistant
                </h2>

                {/* SAMPLE INQUIRIES Section Divider with Horizontal Rules */}
                <div className="relative my-4 sm:my-6 flex items-center justify-center w-full max-w-2xl">
                  <div className="absolute inset-0 flex items-center">
                    <div className="w-full border-t border-[#FFDABE]/12" />
                  </div>
                  <div className="relative px-4 py-0.5 rounded-full bg-[#241812]/80 backdrop-blur-md border border-[#FFDABE]/15 text-[10px] sm:text-[11px] font-mono font-bold tracking-widest text-[#B6A095] uppercase shadow-xs">
                    Sample Inquiries
                  </div>
                </div>

                {/* 4 Sample Cards Grid */}
                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2.5 sm:gap-3 w-full max-w-2xl">
                  {/* Card 1: Attendance requirement? */}
                  <button
                    onClick={() =>
                      handleSendQuestion('What is the minimum attendance requirement for examinations?')
                    }
                    className="p-3.5 sm:p-4 rounded-[20px] bg-gradient-to-br from-[#42291C]/52 via-[#2C1910]/60 to-[#1E110A]/68 backdrop-blur-xl border border-[#FFDABE]/22 shadow-[0_8px_24px_-4px_rgba(0,0,0,0.35),inset_0_1px_0_rgba(255,240,230,0.20)] hover:border-[#FFDABE]/38 hover:shadow-[0_12px_32px_-4px_rgba(0,0,0,0.45),0_0_18px_rgba(234,121,87,0.12)] hover:-translate-y-0.5 transition-all duration-200 flex flex-col items-center justify-center gap-2.5 text-center cursor-pointer group min-h-[115px]"
                  >
                    <GraduationCap className="w-6 h-6 sm:w-7 sm:h-7 text-[#FCE4DA] group-hover:scale-105 transition-transform" />
                    <span className="text-xs sm:text-sm font-medium text-[#FBF8F5] leading-snug">
                      Attendance<br />requirement?
                    </span>
                  </button>

                  {/* Card 2: 10-point grading scale? */}
                  <button
                    onClick={() =>
                      handleSendQuestion('Explain the 10-point relative grading scale and passing marks.')
                    }
                    className="p-3.5 sm:p-4 rounded-[20px] bg-gradient-to-br from-[#42291C]/52 via-[#2C1910]/60 to-[#1E110A]/68 backdrop-blur-xl border border-[#FFDABE]/22 shadow-[0_8px_24px_-4px_rgba(0,0,0,0.35),inset_0_1px_0_rgba(255,240,230,0.20)] hover:border-[#FFDABE]/38 hover:shadow-[0_12px_32px_-4px_rgba(0,0,0,0.45),0_0_18px_rgba(234,121,87,0.12)] hover:-translate-y-0.5 transition-all duration-200 flex flex-col items-center justify-center gap-2.5 text-center cursor-pointer group min-h-[115px]"
                  >
                    <BarChart3 className="w-6 h-6 sm:w-7 sm:h-7 text-[#FCE4DA] group-hover:scale-105 transition-transform" />
                    <span className="text-xs sm:text-sm font-medium text-[#FBF8F5] leading-snug">
                      10-point<br />grading scale?
                    </span>
                  </button>

                  {/* Card 3: Scholarship eligibility? */}
                  <button
                    onClick={() =>
                      handleSendQuestion('What are the eligibility brackets for merit-based scholarships?')
                    }
                    className="p-3.5 sm:p-4 rounded-[20px] bg-gradient-to-br from-[#42291C]/52 via-[#2C1910]/60 to-[#1E110A]/68 backdrop-blur-xl border border-[#FFDABE]/22 shadow-[0_8px_24px_-4px_rgba(0,0,0,0.35),inset_0_1px_0_rgba(255,240,230,0.20)] hover:border-[#FFDABE]/38 hover:shadow-[0_12px_32px_-4px_rgba(0,0,0,0.45),0_0_18px_rgba(234,121,87,0.12)] hover:-translate-y-0.5 transition-all duration-200 flex flex-col items-center justify-center gap-2.5 text-center cursor-pointer group min-h-[115px]"
                  >
                    <Layers className="w-6 h-6 sm:w-7 sm:h-7 text-[#FCE4DA] group-hover:scale-105 transition-transform" />
                    <span className="text-xs sm:text-sm font-medium text-[#FBF8F5] leading-snug">
                      Scholarship<br />eligibility?
                    </span>
                  </button>

                  {/* Card 4: Hostel night-out leave? */}
                  <button
                    onClick={() =>
                      handleSendQuestion('What is the procedure and curfew time for hostel night-out leave?')
                    }
                    className="p-3.5 sm:p-4 rounded-[20px] bg-gradient-to-br from-[#42291C]/52 via-[#2C1910]/60 to-[#1E110A]/68 backdrop-blur-xl border border-[#FFDABE]/22 shadow-[0_8px_24px_-4px_rgba(0,0,0,0.35),inset_0_1px_0_rgba(255,240,230,0.20)] hover:border-[#FFDABE]/38 hover:shadow-[0_12px_32px_-4px_rgba(0,0,0,0.45),0_0_18px_rgba(234,121,87,0.12)] hover:-translate-y-0.5 transition-all duration-200 flex flex-col items-center justify-center gap-2.5 text-center cursor-pointer group min-h-[115px]"
                  >
                    <Bed className="w-6 h-6 sm:w-7 sm:h-7 text-[#FCE4DA] group-hover:scale-105 transition-transform" />
                    <span className="text-xs sm:text-sm font-medium text-[#FBF8F5] leading-snug">
                      Hostel<br />night-out leave?
                    </span>
                  </button>
                </div>
              </div>
            ) : (
              /* Message Thread when conversation exists */
              <div className="space-y-6 max-w-4xl mx-auto">
                {messages.map((msg, index) => {
                  const isUser = msg.role === 'user';

                  return (
                    <div
                      key={msg.id || index}
                      className={`flex flex-col ${isUser ? 'items-end' : 'items-start'} space-y-2`}
                    >
                      <div
                        className={`max-w-2xl rounded-2xl p-4 sm:p-5 text-sm leading-relaxed ${
                          isUser
                            ? 'bg-gradient-to-br from-[#523122]/78 to-[#361E14]/84 backdrop-blur-md text-[#FBF8F5] border border-[#EA7957]/35 shadow-md'
                            : 'bg-gradient-to-br from-[#382318]/70 via-[#26160F]/76 to-[#1A0D08]/82 backdrop-blur-xl border border-[#FFDABE]/20 text-[#FBF8F5] shadow-xl'
                        }`}
                      >
                        {isUser ? (
                          <p className="whitespace-pre-wrap">{msg.content}</p>
                        ) : (
                          <div className="space-y-3">
                            {/* Evidence Status & Knowledge Context */}
                            <div className="flex items-center justify-between gap-2 pb-2 border-b border-[#E7DAD1]/10 flex-wrap">
                              <div className="flex items-center gap-2 flex-wrap">
                                {msg.insufficient_evidence ? (
                                  <span className="inline-flex items-center gap-1.5 text-[10px] font-mono font-semibold text-[#EA7957]">
                                    <AlertCircle className="w-3.5 h-3.5" />
                                    <span>NO RELEVANT EVIDENCE FOUND</span>
                                  </span>
                                ) : (
                                  <span className="inline-flex items-center gap-1.5 text-[10px] font-mono font-semibold text-[#8EC47E]">
                                    <FileCheck2 className="w-3.5 h-3.5 text-[#8EC47E]" />
                                    <span>GROUND-TRUTH ANSWER</span>
                                  </span>
                                )}

                                {msg.context_label && (
                                  <span className="text-[10px] font-mono text-[#D4C2B8] px-2 py-0.5 rounded-md bg-[#180E09]/75 backdrop-blur-md border border-[#E7DAD1]/10">
                                    {msg.context_label}
                                  </span>
                                )}
                              </div>

                              {msg.response_time_ms > 0 && (
                                <span className="text-[10px] text-[#A89284] font-mono">
                                  {msg.response_time_ms}MS
                                </span>
                              )}
                            </div>

                            {/* Markdown Output with Real-Time Stage & Streaming Cursor */}
                            {msg.is_streaming && !msg.content ? (
                              <div className="flex items-center gap-2 py-2 text-xs font-mono text-[#EA7957] animate-pulse">
                                <Loader2 className="w-3.5 h-3.5 animate-spin text-[#EA7957]" />
                                <span>{msg.status_stage || 'Analyzing documents...'}</span>
                              </div>
                            ) : (
                              <div className="prose prose-sm prose-invert max-w-none text-xs sm:text-sm text-[#FBF8F5] leading-relaxed relative">
                                <SafeMarkdown>{msg.content}</SafeMarkdown>
                                {msg.is_streaming && (
                                  <span className="inline-block w-1.5 h-3.5 ml-1 bg-[#EA7957] animate-pulse rounded-xs align-middle" />
                                )}
                              </div>
                            )}

                            {/* Source Citations */}
                            {msg.citations && msg.citations.length > 0 && (
                              <div className="pt-2 border-t border-[#E7DAD1]/10 space-y-1.5">
                                <span className="text-[10px] font-mono font-bold text-[#A89284] uppercase tracking-wider block">
                                  Verified Citations ({msg.citations.length})
                                </span>
                                <div className="flex flex-wrap gap-1.5">
                                  {msg.citations.map((c, cIdx) => (
                                    <button
                                      key={c.id || cIdx}
                                      onClick={() => setActiveCitation(c)}
                                      className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-xs font-mono font-medium bg-[#190F0A]/75 backdrop-blur-md text-[#F5ECE5] hover:border-[#EA7957] border border-[#E7DAD1]/12 shadow-xs transition-all cursor-pointer"
                                      title="Click to view official excerpt"
                                    >
                                      <FileCheck2 className="w-3.5 h-3.5 text-[#EA7957]" />
                                      <span>
                                        {c.document_title || 'Document'} • {c.page_number ? `P.${c.page_number}` : (c.section_title || 'General')}
                                      </span>
                                    </button>
                                  ))}
                                </div>
                              </div>
                            )}

                            {/* Action Bar */}
                            <div className="pt-2 flex flex-wrap items-center gap-2 border-t border-[#E7DAD1]/10 text-xs">
                              <button
                                onClick={() => handleCopyMessage(msg.content)}
                                className="p-1.5 rounded-lg text-[#D4C2B8] hover:text-white hover:bg-[#36231A]/70 transition-colors flex items-center gap-1 font-mono text-[11px] cursor-pointer"
                                title="Copy response"
                              >
                                <Copy className="w-3.5 h-3.5" />
                                <span>Copy</span>
                              </button>

                              <button
                                onClick={() => handleToggleBookmark(msg)}
                                className={`p-1.5 rounded-lg transition-colors flex items-center gap-1 font-mono text-[11px] cursor-pointer ${
                                  msg.is_saved
                                    ? 'text-[#EA7957] font-semibold'
                                    : 'text-[#D4C2B8] hover:text-white hover:bg-[#36231A]/70'
                                }`}
                                title="Bookmark answer"
                              >
                                {msg.is_saved ? <BookmarkCheck className="w-3.5 h-3.5" /> : <Bookmark className="w-3.5 h-3.5" />}
                                <span>{msg.is_saved ? 'Saved' : 'Save'}</span>
                              </button>

                              <button
                                onClick={() => setSimplifyTargetId(msg.id)}
                                className="p-1.5 rounded-lg text-[#D4C2B8] hover:text-white hover:bg-[#36231A]/70 transition-colors flex items-center gap-1 font-mono text-[11px] cursor-pointer"
                                title="Simplify response"
                              >
                                <Sparkles className="w-3.5 h-3.5 text-[#EA7957]" />
                                <span>Simplify</span>
                              </button>
                            </div>

                            {/* Follow-up Suggestions */}
                            {msg.follow_up_suggestions && msg.follow_up_suggestions.length > 0 && (
                              <div className="pt-2 space-y-1">
                                <span className="text-[10px] font-mono font-bold text-[#A89284] uppercase tracking-wider block">
                                  Follow-Up Suggestions
                                </span>
                                <div className="flex flex-wrap gap-1.5">
                                  {msg.follow_up_suggestions.map((fQ, fIdx) => (
                                    <button
                                      key={fIdx}
                                      onClick={() => handleSendQuestion(fQ)}
                                      className="text-left text-xs px-2.5 py-1 rounded-lg bg-[#1E120D]/75 backdrop-blur-md border border-[#E7DAD1]/10 hover:border-[#EA7957]/50 hover:bg-[#2C1B13]/90 text-[#D4C2B8] hover:text-white transition-all cursor-pointer shadow-xs"
                                    >
                                      {fQ}
                                    </button>
                                  ))}
                                </div>
                              </div>
                            )}
                          </div>
                        )}
                      </div>
                    </div>
                  );
                })}

                {/* Loading indicator */}
                {loading && !messages.some((m) => m.is_streaming) && (
                  <div className="flex items-center gap-2.5 text-xs font-mono text-[#D4C2B8] bg-[#221610]/80 backdrop-blur-xl border border-[#E7DAD1]/12 p-3 rounded-xl w-fit shadow-md">
                    <Loader2 className="w-4 h-4 animate-spin text-[#EA7957]" />
                    <span>Retrieving official evidence &amp; synthesizing...</span>
                  </div>
                )}

                <div ref={messagesEndRef} />
              </div>
            )}
          </div>

          {/* Docked Bottom Controls & Composer */}
          <div className="p-3.5 border-t border-[#FFDABE]/15 bg-gradient-to-b from-[#2A1910]/85 to-[#1A0E08]/92 backdrop-blur-2xl space-y-2.5 shrink-0">
            {/* Knowledge Context Selector Bar (Part 4) */}
            <div className="flex items-center justify-between text-xs flex-wrap gap-2.5 px-1">
              <div className="flex items-center gap-2 flex-wrap">
                {/* Active Knowledge Context Display Badge */}
                {selectedFolder ? (
                  <div className="inline-flex items-center gap-2 px-3 py-1.5 rounded-xl bg-gradient-to-r from-[#EA7957]/20 to-white/[0.04] backdrop-blur-md border border-[#EA7957]/50 text-xs shadow-xs">
                    <Folder className="w-3.5 h-3.5 text-[#EA7957]" />
                    <span className="text-[#B6A095] font-mono text-[11px] uppercase">Folder:</span>
                    <span className="font-bold text-[#FBF8F5] max-w-[150px] truncate">{selectedFolder.name}</span>

                    {/* Optional Specific File Selector inside this Folder */}
                    {folderDocuments.length > 0 && (
                      <>
                        <span className="text-[#FFDABE]/30">/</span>
                        {selectedFile ? (
                          <div className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-lg bg-white/[0.08] backdrop-blur-md border border-[#EA7957]/40 text-[#EA7957]">
                            <FileText className="w-3 h-3" />
                            <span className="font-medium text-[#FBF8F5] max-w-[130px] truncate">
                              {selectedFile.title || selectedFile.original_filename}
                            </span>
                            <button
                              type="button"
                              onClick={() => setSelectedFile(null)}
                              className="p-0.5 hover:text-white rounded text-[#B6A095]"
                              title="Clear specific file (keep folder)"
                            >
                              <X className="w-3 h-3" />
                            </button>
                          </div>
                        ) : (
                          <select
                            value=""
                            onChange={(e) => {
                              const found = folderDocuments.find((d) => d.id === e.target.value);
                              setSelectedFile(found || null);
                            }}
                            className="bg-[#1C120D]/90 backdrop-blur-md border border-[#FFDABE]/18 rounded-lg px-2 py-0.5 text-[11px] text-[#DCCAC0] focus:outline-none cursor-pointer"
                          >
                            <option value="">Specific File (Optional)...</option>
                            {folderDocuments.map((doc) => (
                              <option key={doc.id} value={doc.id}>
                                📄 {doc.title}
                              </option>
                            ))}
                          </select>
                        )}
                      </>
                    )}

                    <button
                      type="button"
                      onClick={() => {
                        setSelectedFolder(null);
                        setSelectedFile(null);
                      }}
                      className="p-1 text-[#B6A095] hover:text-white rounded ml-0.5"
                      title="Clear folder selection (Return to automatic search)"
                    >
                      <X className="w-3.5 h-3.5" />
                    </button>
                  </div>
                ) : selectedFile ? (
                  <div className="inline-flex items-center gap-2 px-3 py-1.5 rounded-xl bg-gradient-to-r from-[#EA7957]/20 to-white/[0.04] backdrop-blur-md border border-[#EA7957]/50 text-xs shadow-xs">
                    <FileText className="w-3.5 h-3.5 text-[#EA7957]" />
                    <span className="text-[#B6A095] font-mono text-[11px] uppercase">File:</span>
                    <span className="font-bold text-[#FBF8F5] max-w-[180px] truncate">
                      {selectedFile.title || selectedFile.original_filename}
                    </span>
                    <button
                      type="button"
                      onClick={() => setSelectedFile(null)}
                      className="p-1 text-[#B6A095] hover:text-white rounded ml-0.5"
                      title="Clear file"
                    >
                      <X className="w-3.5 h-3.5" />
                    </button>
                  </div>
                ) : (
                  /* MODE 3: Automatic / Nothing Selected */
                  <div className="inline-flex items-center gap-2 px-3 py-1.5 rounded-xl bg-white/[0.05] backdrop-blur-md border border-[#FFDABE]/15 text-xs shadow-xs">
                    <Sparkles className="w-3.5 h-3.5 text-[#76C893]" />
                    <span className="text-[#DCCAC0] font-medium text-xs">
                      Searching across all your documents
                    </span>
                    <span className="text-[10px] text-[#B6A095] font-mono hidden sm:inline">
                      (Semantic Auto-Selection)
                    </span>
                  </div>
                )}

                {/* Choose Knowledge Folder Button / Dropdown */}
                <div className="relative">
                  <button
                    type="button"
                    onClick={() => setIsFolderPickerOpen(!isFolderPickerOpen)}
                    className="px-3.5 py-1.5 rounded-xl bg-white/[0.06] backdrop-blur-md hover:bg-white/[0.1] border border-[#FFDABE]/18 text-[#F5ECE5] text-xs font-mono font-semibold uppercase tracking-wider flex items-center gap-1.5 shadow-sm transition-all cursor-pointer"
                  >
                    <Folder className="w-3.5 h-3.5 text-[#EA7957]" />
                    <span>{selectedFolder ? 'Change Folder' : 'Choose Folder'}</span>
                    <ChevronDown className="w-3 h-3 text-[#B6A095]" />
                  </button>

                  {/* Dropdown Menu */}
                  {isFolderPickerOpen && (
                    <div className="absolute left-0 bottom-full mb-2 w-72 bg-[#1E120C]/96 backdrop-blur-2xl border border-[#FFDABE]/22 rounded-xl shadow-2xl z-50 overflow-hidden py-1 divide-y divide-[#FFDABE]/10">
                      <div className="p-2.5 bg-white/[0.05] backdrop-blur-md flex items-center justify-between">
                        <span className="text-xs font-bold text-[#FBF8F5] font-mono uppercase tracking-wider flex items-center gap-1.5">
                          <Folder className="w-3.5 h-3.5 text-[#EA7957]" />
                          Select Target Folder / Scope
                        </span>
                        <button
                          type="button"
                          onClick={() => setIsFolderPickerOpen(false)}
                          className="text-[#B6A095] hover:text-white p-0.5"
                        >
                          <X className="w-3.5 h-3.5" />
                        </button>
                      </div>

                      <div className="max-h-60 overflow-y-auto p-1.5 space-y-1">
                        {/* Option: Search all documents */}
                        <button
                          type="button"
                          onClick={() => {
                            setSelectedFolder(null);
                            setSelectedFile(null);
                            setIsFolderPickerOpen(false);
                          }}
                          className={`w-full text-left px-3 py-2 rounded-lg text-xs flex items-center justify-between transition-colors ${
                            !selectedFolder && !selectedFile
                              ? 'bg-[#EA7957]/20 border border-[#EA7957]/40 text-[#EA7957] font-bold'
                              : 'text-[#DCCAC0] hover:bg-white/[0.08]'
                          }`}
                        >
                          <div className="flex items-center gap-2">
                            <Sparkles className="w-3.5 h-3.5 text-[#76C893]" />
                            <span>🌐 All Documents (Automatic)</span>
                          </div>
                          {!selectedFolder && !selectedFile && <Check className="w-3.5 h-3.5" />}
                        </button>

                        {/* Custom Folders */}
                        {folders.length === 0 ? (
                          <div className="p-3 text-center text-xs text-[#B6A095]">
                            <p>No custom folders created yet.</p>
                            <button
                              type="button"
                              onClick={() => {
                                setIsFolderPickerOpen(false);
                                navigate('/student/dashboard');
                              }}
                              className="text-[#EA7957] hover:underline text-[11px] mt-1 inline-block"
                            >
                              + Create one on Dashboard
                            </button>
                          </div>
                        ) : (
                          folders.map((f) => {
                            const isSelected = selectedFolder?.id === f.id;
                            return (
                              <button
                                key={f.id}
                                type="button"
                                onClick={() => {
                                  setSelectedFolder(f);
                                  setSelectedFile(null);
                                  setIsFolderPickerOpen(false);
                                }}
                                className={`w-full text-left px-3 py-2 rounded-lg text-xs flex items-center justify-between transition-colors ${
                                  isSelected
                                    ? 'bg-[#EA7957]/20 border border-[#EA7957]/40 text-[#EA7957] font-bold'
                                    : 'text-[#DCCAC0] hover:bg-white/[0.08]'
                                }`}
                              >
                                <div className="flex items-center gap-2 truncate">
                                  <Folder className="w-3.5 h-3.5 text-[#EA7957] shrink-0" />
                                  <span className="truncate">{f.name}</span>
                                </div>
                                <span className="text-[10px] font-mono text-[#B6A095] shrink-0 ml-2">
                                  {f.documents_count || 0} docs
                                </span>
                              </button>
                            );
                          })
                        )}
                      </div>
                    </div>
                  )}
                </div>
              </div>

              {/* Voice Input Button */}
              <button
                type="button"
                onClick={handleToggleVoice}
                className={`px-3 py-1.5 rounded-xl border text-xs font-mono font-semibold flex items-center gap-1.5 transition-all cursor-pointer shadow-sm ${
                  isListening
                    ? 'bg-[#EA7957] text-white border-[#EA7957] shadow-lg shadow-[#EA7957]/30 animate-pulse'
                    : 'bg-white/[0.06] backdrop-blur-md border-[#FFDABE]/18 text-[#F5ECE5] hover:bg-white/[0.1]'
                }`}
                title="Voice input (speech recognition)"
              >
                {isListening ? <MicOff className="w-3.5 h-3.5" /> : <Mic className="w-3.5 h-3.5 text-[#EA7957]" />}
                <span>{isListening ? 'Listening...' : 'Voice Input'}</span>
              </button>
            </div>

            {/* Input Composer Box */}
            <div className="flex items-center gap-2 bg-[#160D08]/88 backdrop-blur-xl border border-[#FFDABE]/20 rounded-2xl px-4 py-2.5 focus-within:border-[#EA7957] focus-within:ring-1 focus-within:ring-[#EA7957]/30 focus-within:shadow-[0_0_18px_rgba(234,121,87,0.2)] transition-all">
              <textarea
                ref={textareaRef}
                value={inputQuery}
                onChange={(e) => setInputQuery(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && !e.shiftKey) {
                    e.preventDefault();
                    handleSendQuestion();
                  }
                }}
                placeholder="Ask anything about college regulations, attendance, fees, exams... (Enter to send)"
                rows={1}
                className="w-full py-1 text-sm bg-transparent border-none text-[#FBF8F5] focus:outline-none resize-none placeholder:text-[#B6A095] leading-relaxed"
              />

              {loading ? (
                <button
                  type="button"
                  onClick={handleStopGeneration}
                  className="p-2 rounded-xl bg-[#B83E26] hover:bg-[#D4482D] text-white border border-white/25 shadow-[0_4px_16px_rgba(184,62,38,0.4)] transition-all cursor-pointer shrink-0 flex items-center justify-center"
                  title="Stop generation"
                >
                  <div className="w-3.5 h-3.5 bg-white rounded-xs" />
                </button>
              ) : (
                <button
                  onClick={() => handleSendQuestion()}
                  disabled={!inputQuery.trim() || loading}
                  className="p-2 rounded-xl bg-gradient-to-r from-[#EA7957] to-[#D46A48] hover:from-[#F58D68] hover:to-[#EA7957] text-white border border-white/25 shadow-[0_4px_16px_rgba(234,121,87,0.35),inset_0_1px_0_rgba(255,255,255,0.3)] transition-all disabled:opacity-40 cursor-pointer shrink-0 flex items-center justify-center"
                  title="Send inquiry"
                >
                  <Send className="w-4 h-4" />
                </button>
              )}
            </div>
          </div>
        </div>
      </div>

      {/* Modals */}
      <SourceExplorerModal
        isOpen={!!activeCitation}
        onClose={() => setActiveCitation(null)}
        citation={activeCitation}
      />

      <SimplifyModal
        isOpen={!!simplifyTargetId}
        onClose={() => setSimplifyTargetId(null)}
        messageId={simplifyTargetId}
      />

      {feedbackTarget && (
        <FeedbackModal
          isOpen={true}
          onClose={() => setFeedbackTarget(null)}
          messageId={feedbackTarget.messageId}
          initialRating={feedbackTarget.rating}
        />
      )}
    </div>
  );
};
