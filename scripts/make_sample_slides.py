"""Generates examples/sample_slides.pdf (a 12-slide lecture on word embeddings) for testing.
Replace it with your own real course slides for the submission's sample output.

    python scripts/make_sample_slides.py
"""
from pathlib import Path

from reportlab.lib.pagesizes import landscape, A4
from reportlab.pdfgen import canvas

SLIDES = [
    ("Word Embeddings", ["NLP Lecture 5", "From one-hot vectors to Word2Vec and GloVe",
                         "American University of Armenia"]),
    ("Why represent words as vectors?", ["Machine learning models need numeric input",
                                         "One-hot vectors: dimension = vocabulary size (e.g. 50,000)",
                                         "One-hot vectors are sparse and all words are equally distant",
                                         "Goal: dense vectors where similar words are close"]),
    ("The distributional hypothesis", ["\"You shall know a word by the company it keeps\" (Firth, 1957)",
                                       "Words in similar contexts have similar meanings",
                                       "Context = words in a window around the target word",
                                       "Example: 'coffee' and 'tea' both appear near 'cup', 'drink', 'hot'"]),
    ("Count-based methods", ["Build a word-context co-occurrence matrix",
                             "Weight counts with PPMI (positive pointwise mutual information)",
                             "Reduce dimensionality with truncated SVD (LSA)",
                             "Problem: matrix size grows with vocabulary"]),
    ("Word2Vec: Skip-gram", ["Predict context words given the center word",
                             "Window size c, e.g. c = 2 gives 4 context words",
                             "P(o | c) = softmax(u_o . v_c) over the vocabulary",
                             "Each word has two vectors: center v and context u"]),
    ("Word2Vec: CBOW", ["Predict the center word from the average of context vectors",
                        "Faster to train than skip-gram",
                        "Skip-gram works better for rare words"]),
    ("Negative sampling", ["Full softmax over 50k words is expensive",
                           "Instead: binary classification real vs. random (negative) pairs",
                           "Sample k = 5-20 negatives from unigram distribution ^ 3/4",
                           "Loss: -log s(u_o . v_c) - sum_k log s(-u_k . v_c)"]),
    ("GloVe", ["Global Vectors (Pennington et al., 2014)",
               "Fits dot products to log co-occurrence counts",
               "Weighted least squares: f(X_ij)(w_i . w_j + b_i + b_j - log X_ij)^2",
               "Combines count-based statistics with prediction-style training"]),
    ("Measuring similarity", ["Cosine similarity: cos(a, b) = a.b / (|a| |b|)",
                              "Nearest neighbours of 'Yerevan': Tbilisi, Baku, Gyumri",
                              "Analogy: king - man + woman ~ queen",
                              "Evaluate with word similarity datasets (WordSim-353, SimLex-999)"]),
    ("Limitations", ["One vector per word: 'bank' (river) = 'bank' (money)",
                     "Out-of-vocabulary words have no vector -> FastText uses subwords",
                     "Embeddings reflect social biases in the training corpus",
                     "Morphologically rich languages (e.g. Armenian) need subword models"]),
    ("From static to contextual embeddings", ["ELMo, BERT: a different vector for each occurrence",
                                              "Static embeddings still useful: fast, interpretable baselines",
                                              "Next lecture: language models and transformers"]),
    ("Summary", ["Dense vectors capture distributional similarity",
                 "Count-based (PPMI+SVD) vs prediction-based (Word2Vec) vs hybrid (GloVe)",
                 "Negative sampling makes training efficient",
                 "Evaluate intrinsically (similarity, analogy) and extrinsically (downstream tasks)"]),
]


def main(out: Path = Path(__file__).resolve().parent.parent / "examples" / "sample_slides.pdf") -> Path:
    out.parent.mkdir(parents=True, exist_ok=True)
    w, h = landscape(A4)
    c = canvas.Canvas(str(out), pagesize=(w, h))
    for i, (title, bullets) in enumerate(SLIDES, 1):
        c.setFont("Helvetica-Bold", 30)
        c.drawString(60, h - 90, title)
        c.setFont("Helvetica", 18)
        y = h - 160
        for b in bullets:
            c.drawString(80, y, "• " + b)
            y -= 40
        c.setFont("Helvetica", 10)
        c.drawString(w - 80, 30, f"{i}/{len(SLIDES)}")
        c.showPage()
    c.save()
    return out


if __name__ == "__main__":
    print("Wrote", main())
