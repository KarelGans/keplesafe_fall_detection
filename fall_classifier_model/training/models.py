"""Small networks for 4 s windows of micro-Doppler (Doppler-time, 128 x 80) + range-time (81 x 80) maps.

Both are tiny (~0.1-0.2 M parameters, < 1 GB VRAM to train, a few ms per window on a CPU), so they suit an edge box.
"""
import torch
import torch.nn as nn


def conv_bn(cin, cout):
    return [nn.Conv2d(cin, cout, 3, padding=1, bias=False), nn.BatchNorm2d(cout), nn.ReLU(inplace=True)]


class Branch2D(nn.Module):
    """VGG-style 2D CNN with global mean+max pooling -> position-free feature vector."""

    def __init__(self, cin, chans):
        super().__init__()
        layers = []
        for c in chans:
            layers += conv_bn(cin, c) + conv_bn(c, c) + [nn.MaxPool2d(2)]
            cin = c
        self.net = nn.Sequential(*layers)
        self.out_dim = 2 * cin

    def forward(self, x):
        h = self.net(x)
        return torch.cat([h.mean((2, 3)), h.amax((2, 3))], 1)


class FallCNN(nn.Module):
    """Two-branch 2D CNN. The Doppler branch gets an extra |velocity| coordinate channel so global pooling still
    knows *how fast* something moved; the range branch is pooled over range so it cannot memorise where the mats were."""

    def __init__(self, n_dop=128, n_rng=81):
        super().__init__()
        coord = torch.abs(torch.arange(n_dop) - n_dop // 2).float() / (n_dop // 2)
        self.register_buffer("coord", coord.view(1, 1, n_dop, 1))
        self.dop = Branch2D(2, (16, 32, 64))
        self.rng = Branch2D(1, (8, 16, 32))
        self.head = nn.Sequential(nn.Dropout(0.3), nn.Linear(self.dop.out_dim + self.rng.out_dim, 64),
                                  nn.ReLU(inplace=True), nn.Dropout(0.3), nn.Linear(64, 1))

    def forward(self, d, r):
        d = torch.cat([d, self.coord.expand(d.shape[0], 1, -1, d.shape[3])], 1)
        return self.head(torch.cat([self.dop(d), self.rng(r)], 1)).squeeze(1)


class SpecEncoder(nn.Module):
    """Per-time-step encoder: convs, pooling along frequency/range (time pooled once by 2).
    flatten=True keeps the frequency position (velocity); False pools it away (range: no absolute position)."""

    def __init__(self, cin, chans, n_freq, flatten):
        super().__init__()
        layers = []
        for i, c in enumerate(chans):
            layers += conv_bn(cin, c) + [nn.MaxPool2d((2, 2) if i == len(chans) - 1 else (2, 1))]
            cin = c
            n_freq //= 2
        self.net = nn.Sequential(*layers)
        self.flatten = flatten
        self.out_dim = cin * n_freq if flatten else 2 * cin

    def forward(self, x):
        h = self.net(x)                                  # (B, C, F', T')
        if self.flatten:
            return h.permute(0, 3, 1, 2).flatten(2)      # (B, T', C*F')
        return torch.cat([h.mean(2), h.amax(2)], 1).transpose(1, 2)   # (B, T', 2C)


class FallCNNLSTM(nn.Module):
    """CNN front-end per time step + bidirectional LSTM over the 4 s window."""

    def __init__(self, n_dop=128, n_rng=81, hidden=64):
        super().__init__()
        self.dop = SpecEncoder(1, (16, 32, 32), n_dop, flatten=True)
        self.rng = SpecEncoder(1, (8, 16, 16), n_rng, flatten=False)
        self.proj = nn.Sequential(nn.Linear(self.dop.out_dim + self.rng.out_dim, 96), nn.ReLU(inplace=True),
                                  nn.Dropout(0.2))
        self.lstm = nn.LSTM(96, hidden, batch_first=True, bidirectional=True)
        self.head = nn.Sequential(nn.Dropout(0.3), nn.Linear(4 * hidden, 1))

    def forward(self, d, r):
        z = torch.cat([self.dop(d), self.rng(r)], 2)
        h, _ = self.lstm(self.proj(z))
        return self.head(torch.cat([h.mean(1), h.amax(1)], 1)).squeeze(1)


ARCHS = {"cnn": FallCNN, "cnnlstm": FallCNNLSTM}


def build(arch, n_dop, n_rng):
    return ARCHS[arch](n_dop=n_dop, n_rng=n_rng)


def n_params(m):
    return sum(p.numel() for p in m.parameters())
