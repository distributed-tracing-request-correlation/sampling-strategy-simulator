/**
 * Deep links to the explanatory articles, kept in one place so the UI never
 * hard-codes a URL. Mirrors ARTICLES / STRATEGY_EXPLAINER in samplingsim/format.py.
 */

const SITE = 'https://www.distributed-tracing.com/';

export const ARTICLES = {
  head_vs_tail: {
    title: 'Choosing between head-based and tail-based sampling',
    url:
      SITE +
      'distributed-tracing-fundamentals-architecture/' +
      'choosing-between-head-based-and-tail-based-sampling/',
  },
  cheatsheet: {
    title: 'Head-based vs tail-based sampling cheatsheet',
    url:
      SITE +
      'distributed-tracing-fundamentals-architecture/' +
      'choosing-between-head-based-and-tail-based-sampling/' +
      'head-based-vs-tail-based-sampling-cheatsheet/',
  },
  when_tail: {
    title: 'When to use tail-based sampling for microservices',
    url:
      SITE +
      'distributed-tracing-fundamentals-architecture/' +
      'choosing-between-head-based-and-tail-based-sampling/' +
      'when-to-use-tail-based-sampling-for-microservices/',
  },
  storage: {
    title: 'Trace storage backend comparison: Jaeger vs Tempo',
    url:
      SITE +
      'distributed-tracing-fundamentals-architecture/' +
      'trace-storage-backend-comparison-jaeger-vs-tempo/',
  },
  retention: {
    title: 'Configuring Jaeger retention policies for compliance',
    url:
      SITE +
      'distributed-tracing-fundamentals-architecture/' +
      'trace-storage-backend-comparison-jaeger-vs-tempo/' +
      'configuring-jaeger-retention-policies-for-compliance/',
  },
  memory_limiter: {
    title: 'Configuring the batch and memory_limiter processors',
    url:
      SITE +
      'sdk-implementation-context-propagation/' +
      'opentelemetry-collector-pipeline-configuration/' +
      'configuring-the-batch-and-memory-limiter-processors/',
  },
  span_lifecycle: {
    title: 'Span lifecycle and parent-child relationships',
    url:
      SITE +
      'distributed-tracing-fundamentals-architecture/' +
      'span-lifecycle-and-parent-child-relationships/',
  },
};

export const STRATEGY_ARTICLE = {
  none: 'head_vs_tail',
  head_probabilistic: 'head_vs_tail',
  head_rate_limit: 'cheatsheet',
  adaptive: 'cheatsheet',
  tail_errors: 'when_tail',
  tail_latency: 'when_tail',
  tail_composite: 'when_tail',
};

export const STRATEGY_EXPLAINER = {
  none: 'Keep everything. The honest baseline every other row is measured against.',
  head_probabilistic:
    'Decide at the root span and propagate the decision, so traces stay whole. Cheap and ' +
    'stateless, but blind: it cannot know the trace was interesting.',
  head_rate_limit:
    'Each service admits at most N traces/sec. Bounds cost precisely and degrades hardest ' +
    'exactly when traffic spikes.',
  adaptive:
    'Continuously retune the head rate to hold a fixed trace budget. Predictable bills, but ' +
    'the effective rate drops during the incident you wanted to see.',
  tail_errors:
    'Buffer each trace until it completes, then keep every error plus a baseline sample of ' +
    'successes. Perfect error recall, full ingest bandwidth.',
  tail_latency:
    'Keep traces slower than a threshold, plus a baseline. Finds the tail of the latency ' +
    'distribution; misses fast failures.',
  tail_composite:
    'OR several policies together — errors, latency, plus a baseline — which is what most ' +
    'production tail configurations actually look like.',
};
