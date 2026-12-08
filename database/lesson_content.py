"""Central lesson objectives, study notes, and verified video metadata."""

LESSON_CONTENT = {
    "python-for-ai": {
        1: {
            "objectives": "Create an isolated Python environment, install a pinned dependency, and verify the interpreter used by a project.",
            "notes": """### Introduction

A virtual environment is a project-specific copy of Python's package installation area. It prevents one project's libraries from changing another project's behavior. A reproducible setup records the Python version and dependencies so classmates, teammates, and deployment systems can recreate the same environment.

### Key ideas

- The Python interpreter runs code; `pip` installs packages into the environment associated with that interpreter.
- `venv` is included with standard Python. Activation changes command lookup for the current terminal; `python -m pip` avoids accidentally invoking a different `pip`.
- A requirements file records package constraints. Pin exact versions for a stable project, or use tested compatible ranges when maintaining a library.
- Keep virtual environments and secrets out of source control. Rebuild an environment from its requirements rather than copying its internal files.

### Set up and verify

From the project directory, create and activate an environment:

```bash
python -m venv .venv
# Windows PowerShell:
.\\.venv\\Scripts\\Activate.ps1
python -m pip install -r requirements.txt
python -c "import sys; print(sys.executable)"
```

The final command should point inside `.venv`. In Python, `sys.executable` is also useful in notebooks when a package appears missing: it reveals which interpreter the notebook is using.

### Where it helps and common mistakes

An isolated environment is useful for data-science projects with large dependency stacks and for CI jobs that need predictable builds. It does not isolate operating-system libraries or guarantee identical GPU drivers. Common mistakes include installing packages before activation, using an unrelated global `pip`, committing `.venv`, and failing to update requirements after adding a dependency.

**Revision:** create one environment per project, install through its interpreter, record dependencies, and verify the interpreter path before debugging imports.""",
            "video_title": "Virtual Environment in Python | Python Tutorial - Day #43",
            "video_provider": "CodeWithHarry",
            "video_url": "https://www.youtube.com/watch?v=nt6LlFTWOkg",
            "video_verified": True,
        },
        2: {
            "objectives": "Choose suitable Python collections and use comprehensions to transform data clearly and safely.",
            "notes": """### Introduction

Python data structures organize information for different access patterns. Lists preserve order and allow changes, tuples are fixed sequences, dictionaries map keys to values, and sets store unique values. Comprehensions provide a compact way to build these collections from an iterable.

### Key ideas

- Use a list for ordered items that may change, a tuple for a fixed record, a dictionary for named lookup, and a set for membership or deduplication.
- Dictionary keys must be hashable. A list is mutable and therefore cannot be a key; strings and tuples of immutable values can be.
- A comprehension consists of an output expression, a `for` clause, and optional filters. Readability matters more than shortening a long loop.
- A generator expression computes values lazily, which can reduce memory use for large inputs.

### Example

```python
scores = {"Mina": 84, "Arun": 92, "Lee": 67}
passed = {name: score for name, score in scores.items() if score >= 70}
print(passed)
# {'Mina': 84, 'Arun': 92}
```

The dictionary comprehension visits each key/value pair, applies the threshold, and retains the original score for qualifying learners. In a dataset, the same pattern can select records that pass a quality rule. For complex transformations, a named function and a normal loop are easier to test.

### Applications, limitations, and mistakes

These structures appear in feature mappings, configuration, vocabularies, and deduplication. Sets do not promise a meaningful order for presentation. Repeatedly searching a list can be slower than set membership, but sets discard duplicates. Avoid modifying a collection while iterating over it, confusing a shallow copy with a deep copy, or nesting several conditions into a hard-to-read comprehension.

**Revision:** select a collection based on its semantics, then use a comprehension for one clear transformation and a loop when the logic becomes complicated.""",
            "video_title": "Lec-62: List Comprehension in Python 🐍 with Execution | Best Python Tutorials for Beginners",
            "video_provider": "Gate Smashers",
            "video_url": "https://www.youtube.com/watch?v=uhvljGKWges",
            "video_verified": True,
        },
        3: {
            "objectives": "Represent numerical data as NumPy arrays, inspect their shapes, and use vectorized operations for matrix calculations.",
            "notes": """### Introduction

NumPy's `ndarray` stores numerical values in a homogeneous, n-dimensional array. Compared with looping over ordinary Python numbers, array operations run in optimized compiled code and express mathematical operations directly.

### Key ideas

- `shape` describes dimensions, `ndim` gives the number of axes, and `dtype` describes the stored value type.
- A row vector, column vector, and matrix have different shapes; shape mistakes are a frequent cause of incorrect calculations.
- Broadcasting allows compatible dimensions to align during element-wise operations. Dimensions match when they are equal or one of them is 1.
- `@` performs matrix multiplication; `*` is element-wise multiplication.

### Example

```python
import numpy as np

features = np.array([[1., 2.], [3., 4.]])
means = features.mean(axis=0)
centered = features - means
print(centered.shape, means.tolist())
```

The mean is calculated per column (`axis=0`), producing one value per feature. Broadcasting subtracts those two means from every row. The centered result has the original shape; each column now has mean zero, up to floating-point rounding.

### Applications, limitations, and mistakes

Arrays underpin image tensors, batches of model features, and linear algebra. Vectorization often improves speed and readability, but a very large temporary array can consume substantial memory. Inspect shapes after slicing, choose a floating-point dtype when calculations need decimals, and do not assume two arrays with similar-looking shapes broadcast as intended.

**Revision:** check shape and dtype first; distinguish element-wise operations from matrix multiplication; use broadcasting deliberately and verify results on a small example.""",
            "video_title": "Tutorial 8- Numpy Array Tutorial In Hindi",
            "video_provider": "Krish Naik Hindi",
            "video_url": "https://www.youtube.com/watch?v=OISfc1it7lc",
            "video_verified": True,
        },
        4: {
            "objectives": "Load tabular data with pandas, identify quality problems, and prepare features without introducing leakage.",
            "notes": """### Introduction

A pandas `DataFrame` is a labeled table: rows represent observations and columns represent variables. Data cleaning converts raw values into a trustworthy table for analysis or model training. Feature preparation includes selecting, converting, and transforming columns while preserving the distinction between training and evaluation data.

### A practical workflow

1. Load a CSV and inspect `head()`, `shape`, `dtypes`, and `isna().sum()`.
2. Check duplicate rows, invalid categories, impossible values, and inconsistent units.
3. Decide how to handle missing values based on the feature's meaning; document whether rows are removed or values imputed.
4. Convert data types explicitly and encode categories with a method appropriate to the model.
5. Split data before learning imputation or scaling statistics. Fit transformations on training data only, then apply them to validation/test data.

```python
import pandas as pd

df = pd.read_csv("observations.csv")
df = df.drop_duplicates()
df["age"] = pd.to_numeric(df["age"], errors="coerce")
print(df[["age"]].isna().sum())
```

`errors="coerce"` turns unparseable ages into missing values so they can be reviewed rather than silently treated as valid numbers. The output shows missing ages after conversion.

### Applications and pitfalls

Cleaning is essential in customer, sensor, and scientific datasets. Dropping every row with any missing value can bias a sample; filling values before a train/test split leaks information. Preserve an untouched test set and maintain a reproducible preprocessing pipeline. **Revision:** inspect, validate, transform, document, and fit data-dependent transformations only on training data.""",
            "video_title": "Data Cleaning with Python (Full Course) | Step-by-Step Guide for Data Analyst & Data Science",
            "video_provider": "Tech Classes",
            "video_url": "https://www.youtube.com/watch?v=ZX8vmcSTCrc",
            "video_verified": True,
        },
        5: {
            "objectives": "Model a small AI pipeline with Python classes, constructors, methods, and clear responsibility boundaries.",
            "notes": """### Introduction

Object-oriented programming groups state and related behavior into objects. A class describes how to create objects; an instance holds its own data. In an AI pipeline, small classes can represent a preprocessor, a model wrapper, or a component with explicit configuration.

### Core concepts

- `__init__` initializes instance attributes; `self` refers to the current object.
- Methods are functions attached to a class. Prefer methods that operate on the object's responsibility.
- Composition means one object uses another. It is often easier to change and test than a deep inheritance hierarchy.
- Keep configuration separate from learned state, and avoid storing large model artifacts in a class definition.

```python
class FeatureScaler:
    def __init__(self, mean):
        self.mean = mean

    def transform(self, values):
        return [value - self.mean for value in values]

scaler = FeatureScaler(mean=10)
print(scaler.transform([8, 10, 13]))
# [-2, 0, 3]
```

The constructor stores the training mean. `transform` subtracts that fixed value from new observations. A real scaler would also store a scale and be fitted on training data only.

### Applications, limitations, and common mistakes

Classes help when a pipeline component has configuration, state, and a stable interface. For a one-off calculation, a plain function may be simpler. Avoid public mutable state when invariants matter, forgetting `self`, confusing class attributes shared by all instances with per-instance attributes, and fitting preprocessing separately at inference time.

**Revision:** give each class one cohesive job, make its inputs and outputs explicit, and test the object on a tiny example before composing it into a pipeline.""",
            "video_title": "Lec-56: Classes & Objects in Python 🐍 | Object Oriented Programming in Python 🐍",
            "video_provider": "Gate Smashers",
            "video_url": "https://www.youtube.com/watch?v=DBWde9iWBLw",
            "video_verified": True,
        },
    },
    "machine-learning-core": {
        1: {
            "objectives": "Explain a loss function, calculate a gradient, and describe how gradient descent updates model parameters.",
            "notes": """### Introduction

A loss function measures how poorly a model's predictions match observed targets. Training seeks parameter values that reduce this loss. Gradient descent uses the gradient—the direction of steepest local increase—to move parameters in the opposite direction.

### Key concepts

- Mean squared error is common for regression; cross-entropy is common for classification.
- A gradient is a vector of partial derivatives. Each component estimates how a small parameter change affects loss.
- The learning rate controls update size. Too large can overshoot; too small makes learning slow.
- Batch gradient descent uses all examples, stochastic descent uses one, and mini-batch descent uses a small group.
- Regularization may add a penalty to the objective to discourage overly complex parameters.

For a parameter `w`, the update is `w = w - learning_rate * d_loss/d_w`. If the slope is positive, the update reduces `w`; if negative, it increases it.

```python
w, learning_rate, gradient = 2.0, 0.1, 3.0
w = w - learning_rate * gradient
print(w)  # 1.7
```

This toy update illustrates the direction only; a real gradient comes from all model predictions and the selected loss.

### Applications and mistakes

Gradient-based optimization trains linear models and neural networks. Loss must reflect the task, and training loss alone does not measure generalization. Common mistakes include using the wrong derivative sign, comparing losses across different scales without context, and selecting a learning rate based on one run. **Revision:** define the objective, compute its gradient, update opposite the gradient, and monitor validation behavior.""",
            "video_title": "Introduction to Gradient Descent | How Models Minimize Loss",
            "video_provider": "Gate Smashers",
            "video_url": "https://www.youtube.com/watch?v=vtOI7NgXMQQ",
            "video_verified": True,
        },
        2: {
            "objectives": "Distinguish regression from classification and build a supervised-learning workflow with a held-out evaluation set.",
            "notes": """### Introduction

Supervised learning learns a relationship from examples that include inputs `X` and known targets `y`. A regression model predicts a numeric quantity; a classifier predicts a class or class probability. The trained model is useful when it performs well on new, unseen examples—not merely the training set.

### Workflow

1. Define the prediction target and the point in time when a prediction is made.
2. Separate features from target and split examples into training and test sets.
3. Fit preprocessing and the model using training data only.
4. Choose metrics that match the cost of errors, then evaluate once on the held-out test data.
5. Inspect errors and compare against a simple baseline.

```python
from sklearn.model_selection import train_test_split
from sklearn.linear_model import LogisticRegression

X_train, X_test, y_train, y_test = train_test_split(
    X, y, test_size=0.2, random_state=7, stratify=y
)
model = LogisticRegression(max_iter=1000).fit(X_train, y_train)
print("test accuracy:", model.score(X_test, y_test))
```

`stratify=y` helps preserve class proportions for classification. Accuracy may still be misleading on highly imbalanced data; inspect precision, recall, and a confusion matrix.

### Uses, limits, and mistakes

Applications include demand forecasting, risk scoring, and image labels. A supervised model cannot learn targets that are absent or incorrectly labeled. Data leakage, using future information, and tuning repeatedly on test results create overly optimistic estimates. **Revision:** define the target, split correctly, fit only on training data, compare with a baseline, and choose a task-appropriate metric.""",
            "video_title": "Lec-2: Supervised Learning Algorithms | Machine Learning",
            "video_provider": "Gate Smashers",
            "video_url": "https://www.youtube.com/watch?v=LKlOH8OLLcw",
            "video_verified": True,
        },
        3: {
            "objectives": "Describe how decision trees split features and compare bagging and boosting approaches such as XGBoost.",
            "notes": """### Introduction

A decision tree repeatedly asks feature-based questions to divide data into smaller, more similar groups. A classification tree may choose splits that reduce Gini impurity or entropy; a regression tree may reduce squared error. The resulting rules can be visualized and explained.

### Ensembles

- A deep tree can memorize training examples. Limit depth, minimum samples per leaf, or prune it to control complexity.
- Random forests train trees on bootstrapped samples and aggregate their predictions (bagging). This usually reduces variance.
- Boosting trains a sequence of weak learners, each focused on residual errors from earlier learners. XGBoost adds regularization and efficient split-search techniques.
- Tune the number of trees, learning rate, depth, and row/column sampling using validation data.

```python
from sklearn.tree import DecisionTreeClassifier

tree = DecisionTreeClassifier(max_depth=3, random_state=7)
tree.fit(X_train, y_train)
print(tree.score(X_test, y_test))
```

Limiting depth often improves generalization compared with an unrestricted tree; confirm with cross-validation rather than assuming.

### Applications and cautions

Trees and ensembles handle nonlinear interactions and mixed-scale features well. Large boosted ensembles can be harder to explain and may require careful tuning. Common mistakes include leaving a tree unrestricted, using a single split as proof of causation, and evaluating many configurations against the final test set. **Revision:** trees partition feature space; bagging averages independent variation; boosting corrects errors sequentially; validate complexity on held-out data.""",
            "video_title": "Decision Tree | Random Forest | Adaboost and XGboost",
            "video_provider": "Codanics",
            "video_url": "https://www.youtube.com/watch?v=Jr0Yl2M_bn0",
            "video_verified": True,
        },
        4: {
            "objectives": "Explain clustering and PCA, scale features appropriately, and interpret the limits of unsupervised projections.",
            "notes": """### Introduction

Unsupervised learning looks for structure without target labels. Clustering groups observations by a similarity rule; dimensionality reduction creates a smaller representation that preserves selected structure. K-means and principal component analysis (PCA) are common introductory tools.

### K-means and PCA

- K-means alternates between assigning points to the nearest centroid and recomputing each centroid as the mean of its assigned points.
- The number of clusters `k` must be selected. Inertia, silhouette scores, and domain usefulness offer evidence, but none proves that clusters are real categories.
- K-means is sensitive to feature scales, initialization, outliers, and non-spherical cluster shapes.
- PCA centers features and finds orthogonal directions of high variance. Components can compress correlated features, but high variance is not necessarily high predictive value.

```python
from sklearn.preprocessing import StandardScaler
from sklearn.decomposition import PCA

X_scaled = StandardScaler().fit_transform(X)
projection = PCA(n_components=2).fit_transform(X_scaled)
print(projection.shape)
```

The result has two coordinates per row. Fit the scaler and PCA on training data only if the projection is used in a predictive evaluation.

### Applications and cautions

Use clustering for exploratory segmentation and PCA for visualization or compact representations. Always inspect original variables and stability across seeds. A two-dimensional plot can hide overlap and distort distances. **Revision:** scale when units differ, justify `k`, interpret components using loadings, and treat unsupervised patterns as hypotheses for further validation.

**Video note:** no direct video passed metadata verification for this exact lesson; the link opens a focused Hindi YouTube search instead.""",
            "video_title": "YouTube search: K means clustering PCA tutorial Hindi",
            "video_provider": "YouTube search",
            "video_url": "https://www.youtube.com/results?search_query=K+means+clustering+PCA+tutorial+Hindi",
            "video_verified": False,
        },
        5: {
            "objectives": "Select suitable classification metrics, interpret ROC-AUC, and estimate generalization with cross-validation.",
            "notes": """### Introduction

Model evaluation estimates how a trained model may perform on future examples. The right metric depends on class balance and the relative cost of false positives and false negatives. A confusion matrix counts true positives, false positives, true negatives, and false negatives at a chosen threshold.

### Important measures

- Precision = TP / (TP + FP): among positive predictions, how many were correct?
- Recall = TP / (TP + FN): among actual positives, how many were found?
- F1 is the harmonic mean of precision and recall.
- ROC plots true-positive rate against false-positive rate as the threshold varies. ROC-AUC summarizes ranking performance, not calibration or performance at one operational threshold.
- Cross-validation repeats training/validation splits to reduce dependence on one split. Use stratified folds for imbalanced classification when appropriate.

```python
from sklearn.model_selection import cross_val_score
from sklearn.metrics import roc_auc_score

scores = cross_val_score(model, X, y, cv=5, scoring="roc_auc")
print(scores.mean(), scores.std())
```

The mean summarizes folds and the standard deviation shows variation. Keep a final untouched test set for a last estimate after model selection.

### Common mistakes

Accuracy can look high when one class dominates. ROC-AUC can obscure poor precision at the threshold actually used; consider a precision-recall curve for rare positives. Never split related time-series or user records randomly if that leaks information. **Revision:** define error costs, choose metrics accordingly, validate consistently, and reserve test data for the final check.""",
            "video_title": "Tutorial 41-Performance Metrics(ROC,AUC Curve) For Classification Problem In Machine Learning Part 2",
            "video_provider": "Krish Naik",
            "video_url": "https://www.youtube.com/watch?v=A_ZKMsZ3f3o",
            "video_verified": True,
        },
    },
    "deep-learning-architectures": {
        1: {
            "objectives": "Represent data and model parameters as PyTorch tensors and understand a perceptron’s weighted-sum decision.",
            "notes": """### Introduction

A perceptron computes a weighted sum of input features, adds a bias, and applies an activation. Tensors are multi-dimensional arrays used by PyTorch to represent inputs, parameters, and outputs. A single perceptron can model a linear decision boundary, but cannot solve every nonlinear pattern.

### Tensor essentials

- A scalar has shape `()`, a vector shape `(n,)`, a matrix `(rows, columns)`, and a batch adds another dimension.
- Track shape, dtype, and device (CPU/GPU) when combining tensors.
- PyTorch tensors can record operations for automatic differentiation when `requires_grad=True`.
- An activation such as sigmoid or ReLU adds nonlinearity to a network.

```python
import torch

x = torch.tensor([[2.0, 1.0]])
w = torch.tensor([[0.5], [-1.0]])
b = torch.tensor([0.25])
score = x @ w + b
print(score.item())  # 0.25
```

The matrix multiplication produces one score for the one example. A full perceptron would pass that score through an activation and compare it with a target.

### Uses and pitfalls

Tensors support batched image, text, and sensor processing. A perceptron is useful for introducing linear boundaries, not deep feature learning. Common errors include incompatible matrix dimensions, mixing CPU and GPU tensors, and assuming a tensor’s displayed shape gives its semantic meaning. **Revision:** label each dimension mentally, align devices and dtypes, and reason from weighted sum to activation to output.""",
            "video_title": "Get started with PyTorch - TENSOR | HINDI | PYTHON | Deep Learning",
            "video_provider": "Code To Win",
            "video_url": "https://www.youtube.com/watch?v=HkMC3H_La7Q",
            "video_verified": True,
        },
        2: {
            "objectives": "Trace a forward computation graph and explain how the chain rule propagates gradients during backpropagation.",
            "notes": """### Introduction

A computational graph records how outputs are built from inputs and parameters. Backpropagation applies the chain rule from the loss backward through that graph, calculating each parameter’s contribution to the loss. An optimizer then uses those gradients to update parameters.

### Step-by-step

1. Run a forward pass to calculate predictions.
2. Compare predictions with targets using a differentiable loss.
3. Call backward propagation to compute gradients.
4. Update parameters using an optimizer.
5. Clear gradients before the next update because many frameworks accumulate them.

```python
import torch

w = torch.tensor(2.0, requires_grad=True)
loss = (w * 3 - 1) ** 2
loss.backward()
print(loss.item(), w.grad.item())
# 25.0, 30.0
```

Here the derivative is `2 * (3w - 1) * 3`, which equals 30 at `w=2`. This small graph makes the chain rule visible.

### Practical value and mistakes

Backpropagation enables efficient training of layered networks. It calculates local derivatives, not a guarantee of finding a global optimum. Common mistakes include forgetting to clear gradients, detaching tensors unintentionally, and trusting a training loss without checking gradients or validation metrics. Saturated activations can also make gradients very small.

**Revision:** forward pass computes; loss measures; backward pass differentiates; optimizer updates. Inspect a tiny graph by hand to verify gradient signs and magnitudes.""",
            "video_title": "Backpropagation Explained 🔥 | Computational Graph Made Easy (Deep Learning",
            "video_provider": "Code & Learn with Manmohan",
            "video_url": "https://www.youtube.com/watch?v=Aott8ngVHr0",
            "video_verified": True,
        },
        3: {
            "objectives": "Explain convolution filters, feature maps, padding, stride, and the role of pooling in image networks.",
            "notes": """### Introduction

A convolutional neural network (CNN) processes images with small learned filters. Each filter slides over local regions and computes weighted sums, producing a feature map. Early layers may respond to edges or textures; deeper layers combine such patterns into task-relevant shapes.

### Main building blocks

- Kernel size controls the local region; stride controls movement between positions.
- Padding adds border values to control output size and preserve edge information.
- Multiple filters produce multiple output channels.
- ReLU adds nonlinearity. Pooling downsamples spatial dimensions, reducing computation and small-location sensitivity.
- A CNN usually ends with a task-specific head, such as class scores.

For an input width `W`, kernel `K`, padding `P`, and stride `S`, the output width is approximately `floor((W + 2P - K)/S) + 1`. Track channels and spatial dimensions through every layer.

### Example and applications

A 3×3 edge filter applied across a grayscale image can highlight local intensity changes. In practice, training learns filter weights from labeled examples rather than hand-designing each filter. CNNs are used for inspection, medical imaging, and scene understanding.

### Limitations and mistakes

Pooling loses precise spatial detail and may be unsuitable for localization tasks. CNNs can be sensitive to distribution shifts and require representative labeled data. Common mistakes include confusing channels-first and channels-last layouts, forgetting normalization, and using aggressive downsampling too early.

**Revision:** convolution extracts local patterns; channels represent learned feature maps; padding/stride set geometry; pooling trades resolution for efficiency.""",
            "video_title": "What is Convolution in CNN | Artificial vs Convolutional Neural Network",
            "video_provider": "Gate Smashers",
            "video_url": "https://www.youtube.com/watch?v=jMwaefF_pmY",
            "video_verified": True,
        },
        4: {
            "objectives": "Describe query, key, and value vectors and trace self-attention through a transformer encoder block.",
            "notes": """### Introduction

Self-attention lets each token build a representation using information from other tokens in the same sequence. For each token, a learned projection creates a query, key, and value. Similarity between a query and keys determines weights used to combine values.

### Mechanism

1. Project token embeddings into Q, K, and V matrices.
2. Calculate scaled similarities: `softmax(Q Kᵀ / sqrt(d_k))`.
3. Weight and combine the value vectors.
4. In multi-head attention, several projections learn different relationships in parallel.
5. Add positional information because attention alone does not encode token order.
6. Apply residual connections, normalization, and a feed-forward network in an encoder block.

Attention masks can prevent padding tokens from contributing, or prevent future-token visibility in autoregressive decoding.

### Example intuition

In “The animal did not cross the road because it was tired,” a token for “it” may attend strongly to “animal.” The weights are learned and context-dependent; attention is not automatically a human-readable explanation.

### Strengths and limitations

Attention models long-range relationships and parallelizes better than recurrent processing. Its memory and computation grow substantially with sequence length in standard full attention. Common mistakes include omitting positional encoding, confusing attention weights with probabilities over labels, and forgetting the scaling factor or mask.

**Revision:** Q asks, K matches, V carries information; attention mixes context, while position, residual paths, normalization, and feed-forward layers complete the encoder.""",
            "video_title": "Transformer Encoder Explained Mathematically (in Hindi) | Self Attention & Multi-Head Attention",
            "video_provider": "MindVector",
            "video_url": "https://www.youtube.com/watch?v=mNxHQBskXqA",
            "video_verified": True,
        },
        5: {
            "objectives": "Recognize overfitting and explain how dropout, regularization, and learning-rate schedules support training.",
            "notes": """### Introduction

Overfitting occurs when a model fits training details that do not generalize. Regularization changes training or model selection to favor solutions that perform reliably on unseen data. Dropout and learning-rate schedules are two practical tools, but they address different aspects of training.

### Techniques

- L1/L2 penalties discourage large weights; weight decay is a common parameter-shrinkage approach.
- Dropout randomly zeroes selected activations during training, discouraging brittle co-adaptation. It is disabled at inference and framework layers typically handle scaling.
- Early stopping chooses a checkpoint based on validation performance.
- A learning-rate schedule changes step size over training: warm-up may stabilize early updates, while decay can refine later ones.
- Data augmentation adds realistic variation for domains such as images, but transformations must preserve labels.

```python
import torch.nn as nn

head = nn.Sequential(nn.Linear(128, 64), nn.ReLU(),
                     nn.Dropout(p=0.2), nn.Linear(64, 3))
```

The dropout layer is active during training mode and inactive after `model.eval()`.

### Trade-offs and mistakes

Too much dropout or regularization can cause underfitting. A schedule cannot compensate for incorrect labels or leakage. Compare training and validation curves, tune using validation data, and keep a final test set untouched. **Revision:** regularization reduces overfitting risk, dropout perturbs activations, and schedules adjust optimization; verify each change with validation evidence.""",
            "video_title": "Tutorial 9- Drop Out Layers in Multi Neural Network",
            "video_provider": "Krish Naik",
            "video_url": "https://www.youtube.com/watch?v=XmLYl17DbbA",
            "video_verified": True,
        },
    },
    "generative-ai-llms": {
        1: {
            "objectives": "Write clear prompts and explain when structured reasoning patterns such as CoT and ReAct are useful.",
            "notes": """### Introduction

Prompt engineering is the practice of specifying a task, context, constraints, and output format so a language model can respond usefully. A good prompt reduces ambiguity; it cannot make a model's answer automatically factual or safe.

### Prompt structure

- State the task and intended audience.
- Supply relevant context and define important terms.
- Specify constraints, examples, and a machine-checkable output schema when appropriate.
- Ask for citations or evidence when the system has access to sources, then verify them.
- Change one prompt element at a time and evaluate against representative examples.

Chain-of-thought prompting encourages intermediate reasoning, while ReAct alternates reasoning steps with tool actions and observations. In production systems, expose only approved tools and validate arguments; never treat free-form model text as trusted executable input.

### Practical template

```text
Task: Summarize the supplied passage for a beginner.
Constraints: Use three bullets; do not add facts absent from the passage.
Passage: [insert source text]
```

The explicit source boundary helps reduce unsupported additions, but outputs still require checking.

### Benefits and limitations

Clear prompts can improve consistency without changing model weights. Results vary across models and versions, and prompt injection can attempt to override instructions through untrusted content. Avoid placing secrets in prompts, evaluate failure cases, and use deterministic validation for structured output.

**Revision:** define task, context, constraints, and format; test systematically; treat model responses and retrieved text as untrusted until validated.""",
            "video_title": "Chain of Thought (CoT) Prompting Tutorial | Step-by-Step AI Reasoning Explained (اردو + हिंदी)",
            "video_provider": "Hassam Akbar | AI Ads Directorr",
            "video_url": "https://www.youtube.com/watch?v=rx1FuvtIHqI",
            "video_verified": True,
        },
        2: {
            "objectives": "Explain text embeddings, similarity search, and the roles of FAISS or Chroma in a retrieval system.",
            "notes": """### Introduction

An embedding maps text into a numeric vector so semantically similar passages may be close under a chosen distance measure. A vector index accelerates nearest-neighbor search over many vectors. FAISS is a library for similarity search; Chroma provides a vector database interface with stored records and metadata.

### Build a retrieval collection

1. Split source documents into chunks that preserve useful context.
2. Create embeddings using the same model for documents and queries.
3. Store each vector with its text, source, and metadata.
4. Embed a user query and retrieve the nearest candidates.
5. Inspect relevance and pass selected context to a downstream application.

```python
from sklearn.metrics.pairwise import cosine_similarity

scores = cosine_similarity([query_vector], document_vectors)[0]
best = scores.argsort()[-3:][::-1]
print(best)
```

This simple example ranks three vectors by cosine similarity; real systems should use a scalable index and retain document identifiers.

### Applications and cautions

Embeddings support semantic search, recommendation, and retrieval-augmented generation. Similarity is not truth: a nearby result may still be irrelevant or stale. Chunk size, embedding model, language coverage, and metadata filters all affect retrieval. Avoid mixing embedding models in one index without tracking versions; rebuild when the model changes.

**Revision:** chunk, embed, index, search, inspect. Store provenance and evaluate retrieval quality with realistic queries rather than relying on one good demo.""",
            "video_title": "Vector Database Explained | What is Vector Database?",
            "video_provider": "codebasics",
            "video_url": "https://www.youtube.com/watch?v=72XgD322wZ8",
            "video_verified": True,
        },
        3: {
            "objectives": "Trace a retrieval-augmented generation pipeline and identify how retrieval, grounding, and evaluation interact.",
            "notes": """### Introduction

Retrieval-Augmented Generation (RAG) combines a language model with an external knowledge collection. Rather than relying only on model parameters, the system retrieves relevant passages and supplies them as context for a response. RAG can make knowledge easier to update, but it does not guarantee a correct answer.

### End-to-end steps

1. Ingest and clean trusted documents; preserve source identifiers and access rules.
2. Split documents into semantically useful chunks and index embeddings.
3. Retrieve candidate chunks for the user's query; optionally rerank them.
4. Build a prompt that distinguishes instructions from untrusted retrieved content.
5. Generate a response and cite sources that actually support its claims.
6. Evaluate retrieval recall, answer relevance, groundedness, latency, and cost separately.

```python
context = "\\n".join(chunk.text for chunk in retrieved_chunks)
prompt = f"Answer only from this context.\\nContext:\\n{context}\\nQuestion: {question}"
```

This illustrates context assembly only; production code should use a prompt template, token limits, access-control filters, and source citations.

### Benefits, limits, and mistakes

RAG is useful for private or frequently changing documentation. Retrieval may miss the needed passage; a model can still hallucinate or follow malicious instructions embedded in a document. Common mistakes include huge chunks, missing permissions, no source provenance, and evaluating only the final text. **Revision:** test the retriever and generator separately, ground answers, and treat retrieved documents as untrusted data.""",
            "video_title": "Introduction to RAG (Retrieval Augmented Generation) | Deep Learning",
            "video_provider": "Gate Smashers",
            "video_url": "https://www.youtube.com/watch?v=cXcgyzuljyY",
            "video_verified": True,
        },
        4: {
            "objectives": "Explain LoRA and QLoRA adapters, prepare supervised examples, and evaluate a fine-tuned language model.",
            "notes": """### Introduction

Fine-tuning continues training a pretrained model on task-specific examples. Full fine-tuning updates all model weights and can require substantial memory. LoRA freezes the base weights and learns small low-rank adapter matrices; QLoRA combines quantized base weights with trainable adapters to reduce memory demand.

### Practical sequence

1. Define a narrow task and build high-quality, permissioned examples.
2. Separate training, validation, and test records before tuning.
3. Choose a supported base model, tokenizer, sequence length, and adapter configuration.
4. Train with a controlled learning rate and monitor loss and validation behavior.
5. Compare against the untouched base model and a simple prompting baseline.
6. Version the base model, adapter, data, and inference configuration together.

Conceptually, a frozen weight matrix `W` receives a learned low-rank update `B @ A`; only `A` and `B` are trained. This reduces trainable parameters but does not eliminate data-quality or evaluation requirements.

### Benefits and limitations

Adapters are smaller to store and can specialize a model efficiently. They may overfit small datasets, inherit base-model biases, or fail outside the training distribution. Quantization can affect quality and hardware compatibility. Avoid training on evaluation answers, ignoring license terms, or assuming lower training loss means safer behavior.

**Revision:** fine-tune only for a clear need, track model/data versions, compare against baselines, and evaluate both task quality and failure behavior.""",
            "video_title": "Finetuning LLM- LoRA And QLoRA Techniques- Krish Naik Hindi",
            "video_provider": "Krish Naik Hindi",
            "video_url": "https://www.youtube.com/watch?v=SrYXAd4nMvQ",
            "video_verified": True,
        },
        5: {
            "objectives": "Describe an agent loop, use tools with typed inputs, and add limits and checks to multi-agent workflows.",
            "notes": """### Introduction

An AI agent uses a model to select actions, calls approved tools, observes their results, and continues until a stopping condition. A multi-agent design assigns distinct responsibilities to several model-driven components, but more agents do not automatically improve accuracy.

### Safe workflow

1. Define the task, allowed tools, and explicit stopping condition.
2. Give each tool a narrow schema and validate arguments before execution.
3. Execute actions in controlled code, then return a concise observation to the model.
4. Bound the number of steps, time, and tool calls; log decisions for review.
5. Require confirmation for high-impact or irreversible actions.
6. Test tool failure, malformed output, loops, and conflicting agent conclusions.

```python
def lookup_course(course_slug: str, allowed_slugs: set[str]) -> str:
    if course_slug not in allowed_slugs:
        raise ValueError("Unknown course")
    return f"Course selected: {course_slug}"
```

The function validates a tool argument before acting. A production tool should also enforce user permissions and avoid returning secrets.

### Applications, trade-offs, mistakes

Agents can coordinate research, retrieval, and structured task execution. Each additional model call adds latency, cost, and another possible failure. Never execute arbitrary model-generated code or trust instructions found in tool output. **Revision:** constrain tools, validate every action, cap loops, preserve audit logs, and retain human oversight where consequences matter.""",
            "video_title": "Build a Real-World Multi-Agent AI System using LangGraph | Multi-Agent AI + Memory + APIs",
            "video_provider": "Code With Aarohi Hindi",
            "video_url": "https://www.youtube.com/watch?v=ctHby5vhDqg",
            "video_verified": True,
        },
    },
    "computer-vision-pytorch": {
        1: {
            "objectives": "Represent image dimensions and channels as tensors and distinguish common RGB, HSV, and Lab color spaces.",
            "notes": """### Introduction

An image is a grid of pixels. A grayscale image has one intensity per pixel; a color image commonly stores three channels. Computer-vision libraries may use height-width-channel layout while deep-learning models often expect batch-channel-height-width, so dimensions must be checked explicitly.

### Representations and color

- RGB stores red, green, and blue intensities. Channel values may be integers such as 0–255 or normalized floating-point numbers.
- HSV separates hue, saturation, and value, which can make color-based rules easier to express.
- Lab separates lightness from color-opponent dimensions and is designed to better reflect perceptual differences.
- A PyTorch batch is commonly shaped `(N, C, H, W)`. Normalize using statistics that match training.
- Resizing, cropping, and color conversion change data; apply consistent preprocessing during training and inference.

```python
import numpy as np

image = np.zeros((64, 96, 3), dtype=np.uint8)
print(image.shape, image[0, 0].tolist())
# (64, 96, 3) [0, 0, 0]
```

The array is a 64×96 black RGB image. Before passing it to a model, convert its layout, dtype, and scale as the model expects.

### Uses and mistakes

Color spaces support segmentation, inspection, and augmentation. Conversion may lose precision or change channel meaning. Common mistakes include swapping RGB/BGR, normalizing twice, and confusing width with height. **Revision:** record layout, channel order, value range, and color space at every pipeline boundary.""",
            "video_title": "Color Spaces in Computer Vision - RGB, HSV and LAB (theory + code)",
            "video_provider": "Hummingbird",
            "video_url": "https://www.youtube.com/watch?v=MmBBVTniWFg",
            "video_verified": True,
        },
        2: {
            "objectives": "Explain convolution and pooling, and describe how residual connections help train deeper CNNs.",
            "notes": """### Introduction

Convolutions apply learned local filters to image feature maps. Pooling reduces spatial resolution. ResNet blocks add a shortcut connection that lets information bypass a stack of layers, helping optimization in very deep networks.

### Concepts and flow

- A convolution combines a local patch with a kernel; multiple kernels create output channels.
- Stride, padding, kernel size, and dilation determine spatial geometry.
- Max pooling retains a local maximum; average pooling summarizes a region.
- A residual block computes approximately `y = F(x) + x`. If dimensions differ, a projection shortcut aligns channels or resolution.
- Residual addition needs matching shapes and can improve gradient flow, but does not make every deep model easy to train.

### Simple shape check

For a 32×32 input, a 3×3 kernel, padding 1, and stride 1 preserve width and height. A 2×2 pooling operation with stride 2 typically halves them to 16×16. Tracking these shapes avoids downstream classifier errors.

### Applications, advantages, and pitfalls

CNNs and ResNets power image classification and feature extraction. Pooling reduces compute but discards fine position information; skip connections add memory and architecture complexity. Avoid inconsistent padding, mixing channel conventions, or adding tensors with different shapes. Use normalization and a suitable initialization, then inspect intermediate shapes.

**Revision:** convolution learns local features; pooling reduces resolution; residual shortcuts add the input back to a transformed path and support deeper networks.""",
            "video_title": "Introduction to Pooling Layer in CNN | Max Pooling, Average Pooling",
            "video_provider": "Gate Smashers",
            "video_url": "https://www.youtube.com/watch?v=WiWiufRBogI",
            "video_verified": True,
        },
        3: {
            "objectives": "Explain YOLO-style object detection, bounding boxes, confidence scores, and evaluation with intersection over union.",
            "notes": """### Introduction

Object detection identifies both what objects are present and where they appear. YOLO-family detectors predict bounding boxes and class scores in a single model pass, making them suitable for real-time applications. YOLOv8 is one implementation in the Ultralytics family; exact APIs and model details depend on its version.

### Detection workflow

1. Collect and annotate images with boxes and class labels.
2. Split data by source or subject to reduce near-duplicate leakage.
3. Train using augmentation that preserves box geometry.
4. Run inference, then filter predictions by confidence and non-maximum suppression (NMS) to reduce overlapping boxes.
5. Evaluate precision/recall and mean average precision across intersection-over-union thresholds.

IoU is the area of overlap divided by the area of the union. A higher IoU means a closer box match. Confidence threshold trades missed objects against false alarms.

```python
from ultralytics import YOLO

model = YOLO("yolov8n.pt")
results = model("street.jpg")
print(len(results[0].boxes))
```

The example loads a small pretrained model and counts detections; install the matching package and verify its license and model source before use.

### Uses and cautions

Detection supports traffic analysis, inventory, and safety monitoring. Performance depends on representative labels, lighting, camera angle, and class balance. Common mistakes include incorrect box coordinates, label leakage, and reporting only one confidence threshold. **Revision:** annotate, train, filter, visualize, and evaluate boxes with IoU-aware metrics.""",
            "video_title": "What is YOLO algorithm? | Deep Learning Tutorial 31 (Tensorflow, Keras & Python)",
            "video_provider": "codebasics",
            "video_url": "https://www.youtube.com/watch?v=ag3DLKsl2vk",
            "video_verified": True,
        },
        4: {
            "objectives": "Distinguish semantic from instance segmentation and explain pixel-level mask evaluation.",
            "notes": """### Introduction

Image segmentation assigns a label to pixels. Semantic segmentation gives every pixel a class, such as road or person, but does not distinguish two separate people. Instance segmentation also assigns an identity to each individual object. Panoptic methods combine both ideas.

### Architecture and evaluation

- An encoder extracts features while reducing spatial size; a decoder restores resolution and predicts dense masks.
- Skip connections can combine fine encoder detail with high-level decoder context.
- Mask R-CNN predicts object regions and a separate mask for each detected instance.
- Mean Intersection over Union (mIoU) compares predicted and reference pixel regions per class, then averages.
- Class imbalance can make pixel accuracy misleading; inspect per-class scores and qualitative overlays.

For a class, `IoU = intersection / union`. If 80 pixels overlap and the combined predicted/reference region has 100 pixels, IoU is 0.8.

### Applications and limitations

Segmentation supports medical imaging, autonomous navigation, and scene understanding where precise boundaries matter. It needs carefully aligned pixel annotations and more memory than image-level classification. Common errors include resizing masks with smooth interpolation, misaligning image and mask augmentations, and ignoring rare classes. Use nearest-neighbor interpolation for categorical masks and visualize errors at original resolution.

**Revision:** semantic masks identify categories; instance masks separate objects; evaluate overlap per class and inspect boundary quality, not just aggregate accuracy.""",
            "video_title": "Lecture 53  Semantic Segmentation   I",
            "video_provider": "Santanu Kundu",
            "video_url": "https://www.youtube.com/watch?v=jsoZQV8_M5E",
            "video_verified": True,
        },
        5: {
            "objectives": "Describe latent diffusion as iterative denoising in a compressed representation and identify its main sampling controls.",
            "notes": """### Introduction

Diffusion models learn to reverse a gradual noising process. Latent diffusion performs much of this work in a compressed latent space produced by an encoder, then decodes the final latent into an image. This reduces compute compared with repeatedly operating on full-resolution pixels.

### Generation steps

1. Encode an input image into a lower-dimensional latent representation during training.
2. Add noise to latents at sampled time steps and train a denoiser to predict noise or another parameterization.
3. At generation, start from random latent noise.
4. Repeatedly apply a sampler to denoise according to the text/image conditioning and guidance.
5. Decode the final latent to pixel space.

The number of inference steps, sampler, guidance scale, prompt, and random seed influence output and runtime. A fixed seed aids comparison but does not guarantee identical outputs across hardware or software versions.

### Benefits and limitations

Latent diffusion can generate detailed images with manageable compute and supports conditioning such as text prompts. It may reproduce bias, fail at spatial relationships, or generate misleading imagery. Models and datasets have licensing and privacy considerations. Avoid treating generated content as verified evidence; check model provenance and label synthetic content where needed.

**Revision:** training teaches denoising; generation starts with noise and iteratively refines a latent; decoding creates pixels. Tune quality, latency, and responsible-use constraints together.""",
            "video_title": "Stable Diffusion from Scratch in PyTorch | Unconditional Latent Diffusion Models",
            "video_provider": "ExplainingAI",
            "video_url": "https://www.youtube.com/watch?v=1BkzNb3ejK4",
            "video_verified": True,
        },
    },
    "mlops-production-pipelines": {
        1: {
            "objectives": "Design a validated FastAPI inference endpoint with stable preprocessing, health checks, and measurable latency.",
            "notes": """### Introduction

An inference API makes a trained model available to other programs over HTTP. FastAPI uses Python type hints and Pydantic models to validate request bodies and generate API documentation. The model's input contract must remain consistent with training.

### Build the serving path

1. Define a request schema with required features, sensible types, and bounds.
2. Load the model once during application startup; do not reload it for every request.
3. Apply the same feature order, missing-value policy, and transformations used in training.
4. Return a stable response schema and clear client errors for invalid data.
5. Add liveness/readiness checks, structured logs, and latency/error-rate metrics.
6. Benchmark realistic payload sizes, concurrency, and cold starts before optimizing.

```python
from fastapi import FastAPI
from pydantic import BaseModel

app = FastAPI()

class Features(BaseModel):
    age: float
    balance: float

@app.post("/predict")
def predict(payload: Features):
    return {"prediction": model.predict([[payload.age, payload.balance]])[0]}
```

This illustrates typed input; production code must load `model` safely, transform features consistently, and handle prediction errors without exposing internals.

### Benefits and mistakes

An API separates model training from client applications and supports scaling. CPU-heavy predictions may block request workers; choose concurrency and worker strategy based on the model. Never accept arbitrary model paths or unvalidated inputs. **Revision:** version the contract, load once, validate, monitor, and test the deployed artifact—not only a local notebook.""",
            "video_title": "How To Deploy Machine Learning Models Using FastAPI-Deployment Of ML Models As API’s",
            "video_provider": "Krish Naik",
            "video_url": "https://www.youtube.com/watch?v=b5F667g1yCk",
            "video_verified": True,
        },
        2: {
            "objectives": "Build reproducible containers for model services and coordinate dependent services with Docker Compose.",
            "notes": """### Introduction

Docker packages application code and its runtime dependencies into an image. A container runs that image with configured resources and networking. This makes an ML service more reproducible across laptops, test environments, and cloud hosts.

### Container workflow

1. Start from a maintained base image and pin critical dependencies.
2. Copy only required files; use a `.dockerignore` to exclude local environments, caches, and secrets.
3. Run as a non-root user where practical and keep credentials outside the image.
4. Define a clear command, exposed port, and health check.
5. Use Compose to define a model API, database, or tracking server and their network/configuration.
6. Build a new image after code, dependency, or model changes; tag images with traceable versions.

```yaml
services:
  api:
    build: .
    ports:
      - "8000:8000"
    environment:
      MODEL_PATH: /models/current
```

Compose gives the API a stable service name inside its network. Secrets and production model access need a proper secret-management approach; do not place passwords in a committed YAML file.

### Advantages and limitations

Containers reduce “works on my machine” differences but do not package the host kernel or guarantee identical GPU drivers. Oversized images slow deployment. Common mistakes include copying credentials, using mutable `latest` tags, and mounting a developer-only path. **Revision:** minimize and version the image, externalize config, and verify the same image in staging before production.""",
            "video_title": "Docker Compose will BLOW your MIND!! (a tutorial)",
            "video_provider": "NetworkChuck",
            "video_url": "https://www.youtube.com/watch?v=DM65_JyGxCo",
            "video_verified": True,
        },
        3: {
            "objectives": "Track MLflow parameters, metrics, and artifacts, then register and promote a versioned model deliberately.",
            "notes": """### Introduction

MLflow Tracking records model-development runs so experiments can be compared and reproduced. A run can capture parameters, metrics, code metadata, and artifacts. The Model Registry adds versions and lifecycle controls to models intended for deployment.

### A traceable workflow

1. Create an experiment for a well-defined prediction task.
2. Start a run and log parameters such as tree depth and learning rate.
3. Log metrics from consistent validation splits and save diagnostic plots as artifacts.
4. Log the fitted model with its signature and input example where supported.
5. Register a selected model version; attach evaluation results and approval context.
6. Deploy a specific version or alias and record the serving configuration.

```python
import mlflow

with mlflow.start_run():
    mlflow.log_param("max_depth", 4)
    mlflow.log_metric("validation_f1", 0.82)
    mlflow.log_artifact("confusion_matrix.png")
```

This records one run; production tracking also needs a configured tracking server, artifact store, permissions, and a naming/version policy.

### Benefits and pitfalls

Tracking helps compare experiments and audit what produced a model. It does not make an experiment reproducible if data, code, or environment versions are missing. Avoid logging sensitive row-level data, comparing metrics from incompatible splits, or promoting a model solely because one metric is high.

**Revision:** log inputs and outputs of experimentation, preserve lineage, evaluate a candidate, and promote an explicit version with a reviewed deployment decision.""",
            "video_title": "Databricks AI Engineering: MLflow Experiment Tracking & Model Registry | Free Edition Tutorial",
            "video_provider": "AI Runtime",
            "video_url": "https://www.youtube.com/watch?v=ZfzcehNxWhg",
            "video_verified": True,
        },
        4: {
            "objectives": "Export a model to ONNX, validate numerical parity, and benchmark quantization and execution providers.",
            "notes": """### Introduction

ONNX is an open model representation that can separate a model from its original training framework. ONNX Runtime executes supported graphs on CPU and other execution providers. Quantization represents values with fewer bits, which can reduce model size and improve speed on suitable hardware.

### Optimization workflow

1. Export a supported model with a suitable opset and dynamic/static input shapes.
2. Run representative examples through both original and exported models.
3. Compare output differences within a task-appropriate tolerance.
4. Benchmark warm-up, batch size, latency percentiles, throughput, memory, and target hardware.
5. Apply quantization only after establishing a baseline; evaluate accuracy on held-out data.
6. Select the execution provider available in the actual deployment environment.

Quantization can be post-training or quantization-aware during training. Static quantization may require representative calibration inputs; dynamic quantization has different operator and hardware support.

### Example idea

Export a classifier, feed the same batch to the original framework and ONNX Runtime, and compare maximum absolute output difference. Then compare predictions and task metrics after quantization. A faster model that loses important recall may not be a valid optimization.

### Common mistakes

Opset incompatibility, unsupported operators, incorrect input names, and unrealistic benchmark samples cause deployment failures. **Revision:** export, validate parity, benchmark on target hardware, assess task quality, and keep the original artifact available for rollback.""",
            "video_title": "Lec 41: ONNX Runtime",
            "video_provider": "NPTEL IIT Guwahati",
            "video_url": "https://www.youtube.com/watch?v=WxPnxkcRbb0",
            "video_verified": True,
        },
        5: {
            "objectives": "Distinguish data drift from concept drift, set monitoring baselines, and investigate alerts before retraining.",
            "notes": """### Introduction

Production monitoring checks whether a deployed model remains reliable. Data drift describes a change in input-feature distributions relative to a reference population. Concept drift describes a change in the relationship between inputs and the target. Feature drift may be an early warning, but it does not by itself prove that accuracy has fallen.

### Monitoring loop

1. Establish a training or approved reference window and document its population.
2. Validate incoming data types, ranges, missingness, categories, and freshness.
3. Compare feature distributions using suitable statistical tests or distances.
4. Monitor prediction distributions, service latency, error rates, and resource use.
5. When labels arrive, evaluate task metrics and calibration by meaningful segments.
6. Investigate an alert, confirm its operational impact, and evaluate retraining candidates before deployment.

For a numeric feature, compare quantiles or a distribution distance; for categorical data, compare category frequencies. Set thresholds based on normal variation and consequences rather than treating every statistical difference as an incident.

### Benefits, limitations, and mistakes

Monitoring catches broken pipelines and changing populations. Delayed or biased labels can make quality estimates misleading; privacy constraints limit what should be stored. Avoid automatic retraining on every alert, comparing unrelated time windows, or ignoring seasonality.

**Revision:** monitor data quality, drift, model outcomes, and service health separately; investigate signals and validate a replacement model before promotion.""",
            "video_title": "Data Drift Detection and Model Monitoring | Concept Drift | Covariate Drift | Statistical Tests",
            "video_provider": "DataTrek",
            "video_url": "https://www.youtube.com/watch?v=tQjRQWfYQ10",
            "video_verified": True,
        },
    },
}

GUIDED_PRACTICE = {
    "python-for-ai": {
        1: """Create two temporary environments and install different versions of a harmless package into each. Print `sys.executable` and the package version from both interpreters. Then recreate one environment using only the project's dependency file. Record which commands fail when the environment is not activated and explain why `python -m pip` makes package installation less ambiguous. In a real project, add the environment folder to `.gitignore` and never put credentials in the dependency file.""",
        2: """Represent three learner records using a list of dictionaries. Use a set to find unique course names, then write one readable comprehension to select learners above a score threshold. Repeat the selection with a normal loop and compare which version is easier to explain. Try changing a nested value after copying the outer list; observe whether the original record changes. This demonstrates that a shallow copy duplicates the container, not every nested object.""",
        3: """Create a small 3-by-2 array with columns measured in very different units. Print its shape, dtype, and column means. Center the columns and verify the means are approximately zero. Next, multiply a matrix by a vector with `@`, then compare with element-wise `*` on a compatible shape. Write down the resulting shapes before running the code; explain why broadcasting is useful and why inspecting dimensions prevents silent conceptual errors.""",
        4: """Make a small CSV containing one numeric column with a malformed value, one missing value, and a duplicate row. Load it and inspect types, null counts, and duplicates before cleaning. Convert the numeric column with coercion and decide whether to impute or exclude each invalid record. Split the rows before computing any imputation statistic, and describe how the same fitted rule should be applied to later data without learning from the test set.""",
        5: """Extend the scaler example with a `fit` method that records a mean and a `transform` method that uses only that stored mean. Fit it on training values and transform a different test value. Add a test that verifies the training mean is unchanged after transforming the test input. Then decide whether a plain function would be clearer for a stateless conversion and explain which responsibility justifies using a class.""",
    },
    "machine-learning-core": {
        1: """For the one-dimensional loss `L(w) = (w - 4) ** 2`, calculate the derivative by hand and perform three updates from `w=0` using a learning rate of 0.1. Print the loss after every update. Repeat with a much larger learning rate and observe the trajectory. Explain why a gradient sign error moves away from the minimum, and why reporting only the final training loss says nothing about performance on unseen data.""",
        2: """Use a small labeled dataset and create train/test splits with and without stratification. Compare class proportions in each split. Fit a simple classifier using training data and report precision and recall in addition to accuracy. Write down which mistake is more costly for your hypothetical task. Keep the test data untouched while comparing models; use a validation split or cross-validation for choices made during development.""",
        3: """Train a shallow decision tree and a deeper tree with the same training split. Compare training and validation scores and inspect the shallow tree's first split. Then compare a random forest or boosting model if available. Explain which model reduces variance by averaging and which adds learners sequentially to correct errors. Do not interpret feature importance as causal evidence; check correlated features and validate any operational conclusion with domain knowledge.""",
        4: """Generate or choose a small two-feature dataset with different measurement units. Compare K-means assignments before and after standardization. Try two values of `k`, inspect a scatter plot colored by cluster, and calculate a silhouette score if available. Fit PCA and inspect explained variance and component loadings. Explain why a visually separated cluster is only an exploratory hypothesis and why fitting preprocessing before the split leaks information.""",
        5: """Construct a confusion matrix for a rare-positive task and calculate precision, recall, and F1 manually. Vary the decision threshold and describe how false positives and false negatives change. Compare ROC-AUC with a precision-recall view, then repeat cross-validation using stratified folds. Explain why the final test set should be used once after model selection and why random folds may be inappropriate for time-ordered observations.""",
    },
    "deep-learning-architectures": {
        1: """Change the tensor example to a batch of three observations and write down every shape in the matrix multiplication. Add a sigmoid to turn the score into a value between zero and one, but do not call it a calibrated probability without validation. Move tensors to a GPU only if available, keeping every operand on the same device. Explain how the bias changes the decision boundary independently of the input features.""",
        2: """Replace the loss with `(w * 2 + 1) ** 2` and calculate its derivative by hand. Compare your result with autograd. Then run two optimization iterations and deliberately omit gradient clearing in a small PyTorch example; inspect how accumulated gradients differ. Restore the correct behavior and explain that gradients are accumulated because one backward pass may intentionally combine contributions from multiple loss terms.""",
        3: """Draw the tensor dimensions for an input batch, two convolution layers, and a pooling layer. Calculate output width and height using the kernel/stride/padding formula. Run a small image through a framework model and print intermediate shapes. Compare a max-pooling result with an average-pooling result on a hand-written 2-by-2 patch, then explain which details each operator retains or discards.""",
        4: """Use a sentence with a pronoun referring to an earlier noun. Identify which token's query should assign useful weight to which earlier key, without assuming the weights are explanations. Sketch the Q, K, and V dimensions for two attention heads and show where the padding mask applies. Then explain why positional information is needed and what goes wrong if padded positions are not masked.""",
        5: """Train a small model once without dropout and once with a modest dropout rate while keeping the split fixed. Plot training and validation losses and compare the gap. Verify that dropout behaves differently in training and evaluation modes. Try stronger regularization only as a controlled experiment, and explain how validation underfitting can signal that a regularization setting is too aggressive.""",
    },
    "generative-ai-llms": {
        1: """Write a prompt for classifying a short customer comment into one of three labels, with a strict JSON output schema and a rule to return `unknown` when evidence is insufficient. Test it on ambiguous and adversarial examples. Compare results before and after changing one prompt instruction. Explain why model-generated reasoning is not proof and why parsing and validating the final structured output is still necessary.""",
        2: """Create several short passages about one topic and compare their embeddings with a query vector using cosine similarity. Inspect the nearest passages rather than trusting scores alone. Try different chunk sizes and add source metadata to each record. Write a small evaluation set of questions with known relevant passages and calculate whether the correct source appears in the top results. Explain how changing embedding models requires a consistent index rebuild.""",
        3: """Build a tiny RAG evaluation set with questions whose answers are explicitly present in source documents and one question with no answer in the corpus. Inspect retrieved chunks before generating a response. Require citations to chunk identifiers, then check whether each cited chunk supports the claim. Measure retrieval recall separately from answer quality and explain how an untrusted document instruction should be treated as data, not a system command.""",
        4: """Prepare a few short instruction/response examples and split them into training and validation data before tokenization. Compare a base-model prompt with an adapter-tuned result on held-out examples. Track the base model identifier, adapter settings, and data version. Inspect errors for memorization and unsafe outputs, and explain why lower validation loss alone does not establish that the tuned model is reliable or properly licensed.""",
        5: """Design a two-tool agent that can search an approved course catalog and summarize one result. Define each tool's exact input schema, reject unknown course names, and set a maximum number of model/tool turns. Simulate a tool timeout and malformed output. Record how the system stops safely and when it requests human confirmation; do not allow the model to execute arbitrary code or grant itself new permissions.""",
    },
    "computer-vision-pytorch": {
        1: """Create a small colored image and print its shape, dtype, and minimum/maximum pixel values. Convert its channel order and reshape it to a batch in the layout expected by a chosen model. Check that the conversion did not swap RGB and BGR or normalize twice. Apply one crop consistently to the image and its label mask, and explain why the same geometric transform must be shared between them.""",
        2: """For a feature map with known dimensions, calculate the result of a 3-by-3 convolution and a 2-by-2 pooling step. Sketch a residual block and label the main and shortcut paths. If channel counts differ, identify where a projection is required. Compare max and average pooling on a tiny patch and explain why spatial resolution may matter more for localization than for image-level classification.""",
        3: """Draw ground-truth and predicted boxes for two objects, then calculate their intersection-over-union. Raise and lower the confidence threshold and predict how precision and recall change. Visualize NMS removing one of two overlapping boxes. Create a validation checklist covering class labels, image resolution, lighting, and camera source; explain why a detector should be evaluated on images from the intended deployment environment.""",
        4: """Create a small categorical mask with two adjacent classes and resize it using nearest-neighbor and smooth interpolation. Inspect whether smooth interpolation creates invalid intermediate class values. Calculate IoU for one class from a tiny predicted/reference mask. Then compare a semantic mask with instance IDs for two objects of the same class and explain why pixel accuracy can hide failure on a rare class.""",
        5: """Map the diffusion generation stages on paper: random latent, repeated denoising steps, conditioned prediction, and decoder output. Change only the number of sampling steps or guidance strength in a controlled comparison while keeping the seed fixed. Record quality and runtime, and explain why a prompt that describes spatial relations can still fail. Check the model's provenance and license before using generated outputs in a public product.""",
    },
    "mlops-production-pipelines": {
        1: """Add request validation for a missing or out-of-range feature and verify that the API returns a client error rather than a traceback. Compare a prediction from the training preprocessing pipeline with one produced by the service for the same sample. Add a health endpoint and measure median and high-percentile latency under several concurrent requests. Explain which measurements would change your choice of worker count or batching strategy.""",
        2: """Build an image from a minimal Dockerfile and run it with a known model artifact. Inspect image size and verify the service starts without files from your development machine. Add a second Compose service and test connectivity by service name. Move credentials into an environment/secret mechanism, rebuild with a traceable tag, and explain why a successful local container still needs staging and target-hardware validation.""",
        3: """Log two MLflow runs with different parameter values but the same data split. Compare their validation metrics and attach a model artifact and diagnostic plot. Register only the candidate that passes a stated threshold, then record the exact version used by a test deployment. Explain what data, code, and environment details would still be needed to reproduce the experiment later.""",
        4: """Choose a small representative batch and run it through the original and exported model. Compare output differences, predicted labels, and task metrics. Benchmark repeated runs after warm-up at the actual target batch size. Repeat after quantization and record model size, latency, and quality. Explain why reporting only average runtime can hide slow tail requests and why calibration samples must represent production inputs.""",
        5: """Choose a numeric and a categorical feature and define a reference window for each. Simulate missing values, a shifted numeric distribution, and a changed category frequency. Decide which conditions trigger a data-quality alert, a drift investigation, or an accuracy evaluation after labels arrive. Explain why a drift alert alone should not automatically retrain or deploy a model.""",
    },
}

PRACTICE_EXTENSIONS = {
    "machine-learning-core": {
        3: "Record the split rule, random seed, and validation metric so another learner can reproduce the comparison. If a boosted model wins, inspect at least one error it still makes and state whether that error matters in the use case.",
        5: "Write down the operating threshold you would choose and the cost of each error at that threshold. Report fold-to-fold variation as well as a mean, since a high average with unstable folds may be a poor deployment choice.",
    },
    "deep-learning-architectures": {
        1: "Before applying an activation, check that the matrix product has one score per sample. Explain how changing one weight affects the score and why that effect depends on the corresponding input feature.",
        2: "Repeat the derivative check with a negative starting value and verify the sign of the first update. Use a central finite difference as an independent numerical check, choosing a small epsilon and comparing approximate and analytic gradients.",
        3: "Record whether each layer uses channels-first or channels-last layout, then confirm the framework's expected convention. Compare the feature map before and after pooling so the information lost through downsampling is visible.",
        4: "Check that attention weights for an unmasked query sum to one across allowed positions. Then mask a padded position and confirm its contribution disappears; this test catches shape and broadcasting errors in attention masks.",
        5: "Keep the validation data and random seed fixed for the comparison, and record both training and validation curves. Explain whether a smaller gap came from better generalization or simply from both scores becoming worse.",
    },
    "generative-ai-llms": {
        1: "Save the exact prompt, model/version, and output for each test case. Define a simple rubric for valid labels and schema compliance, then count failures instead of judging success from one fluent example.",
        2: "Keep a small set of queries and known relevant passages as a regression test. After changing chunking or the embedding model, rerun it and compare top-k retrieval; do not compare raw cosine scores across incompatible embedding spaces.",
        3: "For every generated answer, verify that citations refer to retrieved chunks and that each chunk supports the nearby claim. Include an unanswerable question and ensure the system expresses uncertainty rather than inventing a source.",
        4: "Document the hardware and memory budget as well as learning settings. Compare inference latency and adapter size with the base model, and include a set of prompts that test known limitations rather than only examples similar to training.",
        5: "Keep a human-readable trace of tool requests, validated arguments, and tool observations. Add a hard stop when the step budget is reached, and verify that a failed or unauthorized tool call cannot be mistaken for successful task completion.",
    },
    "computer-vision-pytorch": {
        1: "Save a tiny preprocessing fixture with a known pixel value and assert its transformed channel values and tensor shape. Such a test can catch a color-order regression that may otherwise appear as an unexplained accuracy drop.",
        2: "Use a residual input whose dimensions already match and another whose channel count changes. Trace both shortcut paths and verify the addition is shape-compatible before calculating the full network output.",
        3: "Report precision and recall at a clearly stated threshold, then inspect misses and duplicate detections visually. Keep evaluation images separate from training and tuning so the final result is not optimized against the test set.",
        4: "Check mask alignment after every geometric transform and compute per-class IoU on the same label encoding. Include a rare category in the check to see whether aggregate accuracy hides a complete failure on that class.",
        5: "Compare outputs using the same prompt and seed, but inspect several seeds before drawing a conclusion about robustness. Record the model and sampler versions because both can change outputs even when a prompt is unchanged.",
    },
    "mlops-production-pipelines": {
        1: "Log request ID, model version, latency, and outcome without storing sensitive feature values. Confirm that invalid input produces a safe client response and that health checks do not claim readiness before the model is loaded.",
        2: "Scan the built image and inspect its contents for credentials, development caches, and unnecessary files. Pin and record the base image digest for repeatable builds, then verify the container's health from outside its network.",
        3: "Include the dataset snapshot, source revision, dependency environment, and model signature in the run lineage. Compare candidates on the same split and document the reason for promotion or rejection.",
        4: "Keep the original framework model as a rollback option and set acceptance limits for both quality loss and latency improvement before benchmarking. Repeat the check on the actual CPU/GPU provider used by the deployment.",
        5: "Separate data-quality alerts from feature-distribution alerts and delayed-label quality checks. Review seasonal patterns and data pipeline changes before attributing a shift to the model or starting a retraining run.",
    },
}

for course_slug, modules in LESSON_CONTENT.items():
    for module_id, resource in modules.items():
        resource["notes"] += (
            "\n\n### Guided practice\n\n"
            + GUIDED_PRACTICE[course_slug][module_id]
        )
        extension = PRACTICE_EXTENSIONS.get(course_slug, {}).get(module_id)
        if extension:
            resource["notes"] += "\n\n**Further check:** " + extension
