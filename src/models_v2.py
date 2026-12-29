"""Model v2: logistic regression, LightGBM ve Keras Sequential (MLP, çok epoch + erken durdurma).

ORTAK EĞİTİM YÖNTEMİ (üç model için de aynı, adil kıyas için)
  1. Eğitim satırları tarihe göre sıralanır; ilk %85'i modeli fit eder, son %15'i (doğrulama) iki iş yapar:
       - Keras için erken durdurma (val_loss artmaya başlayınca epoch döngüsü durur, en iyi ağırlıklar geri yüklenir),
       - karar EŞİĞİNİN seçimi.
  2. EŞİK: "olasılık > 0.5 ise yukarı" kuralı sınıf dengesizliğinde modeli hep çoğunluğa iter ve confusion matrix tek
     sütunlu çıkar. Bunun yerine eşik doğrulama kesitinde seçilir:
       - 'up'      -> dengeli doğruluğu (balanced accuracy) en yükseğe çıkaran eşik; tahmin edilen "yukarı" oranı
                      %30-%70 arasında kalacak şekilde sınırlıdır (modelin iki sınıfı da kullanması için).
       - 'breakout'-> F1'i en yükseğe çıkaran eşik; tahmin edilen "kırılma" oranı %3-%30 arasında sınırlıdır.
  3. Test dönemine HİÇ bakılmaz: ağırlıklar, erken durdurma ve eşik yalnızca eğitim penceresinden gelir.

Keras bir BAĞIMLILIKTIR (tensorflow-cpu + keras). Kurulu değilse 'mlp' modeli atlanır, diğerleri çalışır.
"""
from __future__ import annotations

import os
import numpy as np
from lightgbm import LGBMClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import balanced_accuracy_score, f1_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

RANDOM_STATE = 42
VAL_FRACTION = 0.15
MODEL_NAMES_V2 = ["logreg", "lgbm", "mlp"]       # sürüm eki: _v2 (ör. mlp_v2)
EPOCHS = int(os.getenv("MLP_EPOCHS", "100"))     # üst sınır; erken durdurma genelde çok daha önce keser
PATIENCE = 8
BATCH = 512
THRESH_RANGE = {"up": (0.30, 0.70), "breakout": (0.03, 0.30)}    # izin verilen "tahmin edilen pozitif" oranı


def version_v2(model: str) -> str:
    return f"{model}_v2"


def keras_available() -> bool:
    try:
        os.environ.setdefault("KERAS_BACKEND", "tensorflow")
        os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")
        os.environ.setdefault("TF_ENABLE_ONEDNN_OPTS", "0")
        import keras  # noqa: F401
        import tensorflow as tf
        tf.get_logger().setLevel("ERROR")                  # "retracing" gibi gürültülü uyarıları sustur
        return True
    except Exception:  # noqa: BLE001
        return False


class KerasMLP:
    """Sequential: Dense(64) -> Dropout -> Dense(32) -> Dropout -> sigmoid. Binary crossentropy, Adam, erken durdurma."""

    def __init__(self, target: str):
        self.target = target
        self.scaler = StandardScaler()
        self.model = None
        self.epochs_trained = 0

    def fit(self, X, y, Xv, yv):
        import keras
        from keras import layers
        keras.utils.set_random_seed(RANDOM_STATE)
        Xs, Xvs = self.scaler.fit_transform(X), self.scaler.transform(Xv)
        self.model = keras.Sequential([
            layers.Input(shape=(Xs.shape[1],)),
            layers.Dense(64, activation="relu", kernel_regularizer=keras.regularizers.l2(1e-4)),
            layers.Dropout(0.3),
            layers.Dense(32, activation="relu", kernel_regularizer=keras.regularizers.l2(1e-4)),
            layers.Dropout(0.2),
            layers.Dense(1, activation="sigmoid"),
        ])
        self.model.compile(optimizer=keras.optimizers.Adam(1e-3), loss="binary_crossentropy")
        cw = None
        if self.target == "breakout":                      # nadir sınıfı ağırlıklandır
            pos = max(float(y.mean()), 1e-3)
            cw = {0: 1.0, 1: (1 - pos) / pos}
        hist = self.model.fit(Xs, y, validation_data=(Xvs, yv), epochs=EPOCHS, batch_size=BATCH, verbose=0,
                              class_weight=cw,
                              callbacks=[keras.callbacks.EarlyStopping(monitor="val_loss", patience=PATIENCE,
                                                                       restore_best_weights=True)])
        self.epochs_trained = len(hist.history["loss"])
        return self

    def predict_proba1(self, X):
        return self.model.predict(self.scaler.transform(X), verbose=0, batch_size=4096).ravel()


class SkModel:
    def __init__(self, name: str, target: str):
        cw = "balanced" if target == "breakout" else None
        if name == "logreg":
            self.est = Pipeline([("s", StandardScaler()),
                                 ("c", LogisticRegression(C=0.1, max_iter=2000, class_weight=cw))])
        elif name == "lgbm":
            self.est = LGBMClassifier(n_estimators=300, learning_rate=0.03, num_leaves=15, min_child_samples=200,
                                      subsample=0.8, subsample_freq=1, colsample_bytree=0.8, reg_lambda=10.0,
                                      class_weight=cw, random_state=RANDOM_STATE, n_jobs=1, verbose=-1)
        else:
            raise ValueError(name)
        self.epochs_trained = 0

    def fit(self, X, y, Xv=None, yv=None):
        self.est.fit(X, y)
        return self

    def predict_proba1(self, X):
        return self.est.predict_proba(X)[:, 1]


def pick_threshold(y_val: np.ndarray, p_val: np.ndarray, target: str) -> float:
    """Doğrulama kesitinde eşik seç (yukarıdaki açıklamaya bakın). Tek sınıflıysa 0.5."""
    if len(np.unique(y_val)) < 2 or len(y_val) < 50:
        return 0.5
    lo, hi = THRESH_RANGE[target]
    # "tahmin edilen pozitif oranı" lo..hi olacak eşik adayları: olasılık dağılımının (1-hi)..(1-lo) kantilleri
    cands = np.unique(np.quantile(p_val, np.linspace(1 - hi, 1 - lo, 41)))
    score = (lambda t: balanced_accuracy_score(y_val, p_val >= t)) if target == "up" \
        else (lambda t: f1_score(y_val, p_val >= t, zero_division=0))
    return float(max(cands, key=score))


def fit_predict(model: str, target: str, X: np.ndarray, y: np.ndarray, X_new: np.ndarray):
    """Sıralı (tarihe göre) eğitim verisiyle model + eşik üretir, X_new için olasılık döndürür.
    Döner: (prob, threshold, epochs_trained)."""
    n_val = max(int(len(y) * VAL_FRACTION), 1)
    Xf, yf, Xv, yv = X[:-n_val], y[:-n_val], X[-n_val:], y[-n_val:]
    if len(np.unique(yf)) < 2:
        return np.full(len(X_new), float(yf.mean())), 0.5, 0
    est = KerasMLP(target) if model == "mlp" else SkModel(model, target)
    est.fit(Xf, yf, Xv, yv)
    thr = pick_threshold(yv, est.predict_proba1(Xv), target)
    return est.predict_proba1(X_new), thr, est.epochs_trained
