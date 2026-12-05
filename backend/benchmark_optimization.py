import os
import sys
import time
import json

sys.path.insert(0, os.path.abspath(os.path.dirname(__file__)))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')

import django
django.setup()

from django.test import RequestFactory
from accounts.models import User
from documents.models import Document, DocumentChunk
from chat.models import Conversation, Message
from rag.services.embeddings import embedding_service
from rag.services.retriever import retriever
from rag.services.cache_service import cache_service
from rag.services.pipeline import RAGPipeline
from chat.views import AskQuestionView, AskQuestionStreamView

def run_benchmarks():
    print("=" * 70)
    print("MORPHEUS PRODUCTION PERFORMANCE & LATENCY OPTIMIZATION BENCHMARK")
    print("=" * 70)

    # 1. Benchmark Query Embedding (Cold vs Warm Cache)
    test_query = "What is the policy for minimum attendance and course condonation?"
    print(f"\n[BENCHMARK 1] Query Embedding Caching:")
    print(f"Query: '{test_query}'")

    # Invalidate query cache first to measure cold
    import hashlib
    from django.core.cache import cache
    norm_q = test_query.strip().lower()
    q_key = f"rag:qemb:{hashlib.md5(norm_q.encode('utf-8')).hexdigest()}"
    cache.delete(q_key)

    t0 = time.perf_counter()
    vec_cold = embedding_service.embed_text(test_query, use_cache=True)
    t_cold = (time.perf_counter() - t0) * 1000

    t1 = time.perf_counter()
    vec_warm = embedding_service.embed_text(test_query, use_cache=True)
    t_warm = (time.perf_counter() - t1) * 1000

    speedup_emb = t_cold / max(t_warm, 0.001)
    print(f"  - Cold Embedding Inference : {t_cold:.2f} ms")
    print(f"  - Warm Cached Embedding    : {t_warm:.3f} ms")
    print(f"  - Query Embedding Speedup  : {speedup_emb:.1f}x faster")
    assert vec_cold == vec_warm, "Embeddings must match identically!"

    # 2. Benchmark Hybrid Retrieval (Cold vs Warm Cache)
    print(f"\n[BENCHMARK 2] Hybrid Retrieval (Dense + Sparse + RRF):")
    # Ensure test document exists
    admin_user = User.objects.filter(is_superuser=True).first() or User.objects.first()
    doc = Document.objects.filter(title="Academic Attendance Regulations").first()
    if not doc:
        doc = Document.objects.create(
            title="Academic Attendance Regulations",
            original_filename="regulations.pdf",
            category="Attendance",
            document_status="indexed",
            visibility="published",
            uploaded_by=admin_user
        )
        content_text = "Students are strictly required to have a minimum of 75% attendance in each registered course to be eligible to sit for end-term examinations. A medical condonation up to 10% may be granted with valid hospital documentation approved by the Dean of Academic Affairs."
        DocumentChunk.objects.create(
            document=doc,
            chunk_index=0,
            page_number=3,
            section_title="Attendance Criteria and Condonation",
            content=content_text,
            embedding=embedding_service.embed_text(content_text)
        )

    # Invalidate retrieval cache to test cold
    cache_service.invalidate_retrieval_cache()

    t_ret_0 = time.perf_counter()
    cold_results = retriever.retrieve(query=test_query, user=admin_user, scope='all')
    t_ret_cold = (time.perf_counter() - t_ret_0) * 1000
    metrics_cold = retriever.last_metrics

    t_ret_1 = time.perf_counter()
    warm_results = retriever.retrieve(query=test_query, user=admin_user, scope='all')
    t_ret_warm = (time.perf_counter() - t_ret_1) * 1000
    metrics_warm = retriever.last_metrics

    speedup_ret = t_ret_cold / max(t_ret_warm, 0.001)
    print(f"  - Cold Retrieval Total    : {t_ret_cold:.2f} ms")
    print(f"    * Dense Semantic Time   : {metrics_cold.get('dense_time_ms', 0):.2f} ms")
    print(f"    * Sparse Keyword Time   : {metrics_cold.get('sparse_time_ms', 0):.2f} ms")
    print(f"    * RRF Fusion Time       : {metrics_cold.get('fusion_time_ms', 0):.2f} ms")
    print(f"    * Chunks Retrieved      : {len(cold_results)}")
    print(f"  - Warm Cached Retrieval   : {t_ret_warm:.3f} ms")
    print(f"  - Retrieval Speedup       : {speedup_ret:.1f}x faster (Cache HIT: {metrics_warm.get('cache_hit')})")

    # 3. Benchmark End-to-End Latency Breakdown in Synchronous API
    print(f"\n[BENCHMARK 3] Synchronous Pipeline Latency Breakdown:")
    pipeline_res = RAGPipeline.execute(query=test_query, user=admin_user, scope='all')
    breakdown = pipeline_res.get('latency_breakdown', {})
    print(f"  - Total Pipeline Latency   : {pipeline_res.get('response_time_ms')} ms")
    print(f"  - Retrieval Stage          : {breakdown.get('retrieval_ms')} ms")
    print(f"  - Gemini Generation Stage  : {breakdown.get('generation_ms')} ms")
    print(f"  - Citation Resolution Stage: {breakdown.get('citation_resolution_ms')} ms")
    print(f"  - Answer Length            : {len(pipeline_res.get('answer', ''))} characters")
    print(f"  - Citations Count          : {len(pipeline_res.get('citations', []))}")

    # 4. Benchmark Server-Sent Events (SSE) Streaming Pipeline & TTFT
    print(f"\n[BENCHMARK 4] SSE Real-Time Streaming & Time-To-First-Token (TTFT):")
    t_stream_start = time.perf_counter()
    ttft_ms = None
    token_count = 0
    stream_output_chunks = []
    final_output = None

    stream_generator = RAGPipeline.execute_stream(
        query=test_query,
        user=admin_user,
        scope='all'
    )

    for event_type, payload in stream_generator:
        now_ms = (time.perf_counter() - t_stream_start) * 1000
        if event_type == 'status':
            print(f"  [{now_ms:6.1f}ms] STAGE   : {payload}")
        elif event_type == 'token':
            if ttft_ms is None:
                ttft_ms = now_ms
                print(f"  [{now_ms:6.1f}ms] FIRST-TOKEN (TTFT) RECEIVED! >>> '{payload[:30]}...'")
            token_count += 1
            stream_output_chunks.append(payload)
        elif event_type == 'complete':
            final_output = payload
            total_stream_ms = now_ms
            print(f"  [{now_ms:6.1f}ms] STREAM COMPLETE! (Total tokens: {token_count})")

    print("\n" + "=" * 70)
    print("LATENCY & RESPONSIVENESS IMPROVEMENT SUMMARY:")
    print("=" * 70)
    print(f"• Baseline Blocking Response Latency : ~{pipeline_res.get('response_time_ms', 5000):.0f} ms (User had to wait full duration)")
    print(f"• Streaming Time-To-First-Token (TTFT): {ttft_ms:.1f} ms")
    if ttft_ms:
        perceived_speedup = (pipeline_res.get('response_time_ms', 5000) / ttft_ms)
        print(f"• Perceived Responsiveness Boost     : {perceived_speedup:.1f}x FASTER to start reading!")
    print(f"• Warm Retrieval Latency             : {t_ret_warm:.3f} ms (sub-millisecond!)")
    print(f"• Invalidation Strategy              : O(1) Version Tagging (Instant cache invalidation)")
    print("=" * 70)

if __name__ == '__main__':
    run_benchmarks()
