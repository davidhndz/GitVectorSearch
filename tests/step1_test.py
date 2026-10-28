import math, sys

import ollama 

MODEL = "qwen3-embedding:0.6b"

def embed(texts):
    return ollama.embed(model=MODEL, input=texts)["embeddings"]

def cosine_similarity(a, b):
    dot = sum(x * y for x, y in zip(a,b))
    return dot / math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    
try:
    hello = embed(["hello"])[0]

except Exception as e:
    sys.exit(f"Embedding failed: {e}\n Is ollamma runnings? Did you pull{MODEL}")

print("Vector length:", len(hello))

retry_a = """public async Task RetryAsync(Func<Task> action, int maxRetries)
{
    for (var i = 0; i < maxRetries; i++)
    {
        try { await action(); return; }
        catch { await Task.Delay(1000 * (i + 1)); }
    }
}"""
retry_b = """public async Task<bool> TryWithBackoffAsync(Func<Task> work, int attempts)
{
    var delay = 500;
    while (attempts-- > 0)
    {
        try { await work(); return true; }
        catch { await Task.Delay(delay); delay *= 2; }
    }
    return false;
}"""
unrelated = """public string FormatInvoiceNumber(int year, int sequence)
{
    return $"INV-{year}-{sequence:D6}";
}"""

a, b, c = embed([retry_a, retry_b, unrelated])
print("similar:  ", round(cosine_similarity(a, b), 3))
print("unrelated:", round(cosine_similarity(a, c), 3))
print("PASS" if cosine_similarity(a, b) > cosine_similarity(a, c) else "FAIL")
