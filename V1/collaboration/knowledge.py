"""Local latent semantic indexing, fitted only on the retrieved research corpus."""
import re
import numpy as np

GROUPS = ('candlestick candles wick chart vision resnet cnn',
          'liquidity turnover volume microstructure trading',
          'hits wins precision accuracy success',
          'sector industry breadth peers',
          'failures losses misses downside',
          'forward prospective unseen shadow',
          'results findings evidence experiment research',
          'earnings fundamentals profits disclosures',
          'risk volatility stress drawdown')
VOCAB = {word:'topic'+str(i) for i,words in enumerate(GROUPS) for word in words.split()}


def similarity(query,documents):
    from collections import Counter
    def tokenize(t):
        words = re.findall(r'[a-z0-9]{3,}',t.lower())
        return Counter([VOCAB.get(w,w) for w in words])
    docs = [tokenize(s) for s in documents]
    freq = Counter(w for d in docs for w in d)
    vocab = {k:i for i,(k,n) in enumerate(freq.most_common(1000))}
    x = np.zeros((len(docs)+1,len(vocab)),dtype=float)
    for i,d in enumerate([*docs,tokenize(query)]):
        for w,n in d.items():
            if w in vocab:
                x[i,vocab[w]] = (1+np.log(n))*(1+np.log((len(docs)+1)/(1+freq[w])))
    def unit(m):
        return m/np.maximum(np.linalg.norm(m,axis=1,keepdims=True),1e-9)
    x = unit(x)
    raw = x[:-1]@x[-1]
    if len(docs)<5 or not raw.any():
        return raw
    # The eigenvectors of the document Gram matrix give truncated SVD embeddings.
    values,u = np.linalg.eigh(x[:-1]@x[:-1].T)
    k = min(32,len(docs)//2)
    basis = u[:,-k:][:,values[-k:]>1e-8]
    z = unit(np.vstack([basis*np.sqrt(values[-basis.shape[1]:]),(raw@basis)/np.sqrt(values[-basis.shape[1]:])]))
    return .65*raw+.35*(z[:-1]@z[-1])
