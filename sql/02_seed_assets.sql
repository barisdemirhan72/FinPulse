-- Takip edilen 16 varlık. Sembollerin hepsi yfinance (Yahoo Finance) formatındadır.
-- ".IS" eki Borsa İstanbul demektir. "=X" döviz, "=F" vadeli işlem (futures) demektir.
INSERT INTO assets (ticker, name, asset_type, currency) VALUES
    -- Endeksler
    ('XU100.IS',  'BIST 100',                    'index',     'TRY'),
    ('XU030.IS',  'BIST 30',                     'index',     'TRY'),
    ('^GSPC',     'S&P 500',                     'index',     'USD'),
    -- Borsa İstanbul hisseleri (farklı sektörler)
    ('THYAO.IS',  'Türk Hava Yolları',           'equity',    'TRY'),
    ('GARAN.IS',  'Garanti BBVA',                'equity',    'TRY'),
    ('ASELS.IS',  'Aselsan',                     'equity',    'TRY'),
    ('EREGL.IS',  'Ereğli Demir Çelik',          'equity',    'TRY'),
    ('KCHOL.IS',  'Koç Holding',                 'equity',    'TRY'),
    ('BIMAS.IS',  'BİM Mağazalar',               'equity',    'TRY'),
    ('TUPRS.IS',  'Tüpraş',                      'equity',    'TRY'),
    -- Döviz
    ('USDTRY=X',  'Amerikan Doları / TL',        'fx',        'TRY'),
    ('EURTRY=X',  'Euro / TL',                   'fx',        'TRY'),
    -- Emtia
    ('GC=F',      'Altın (ons, vadeli)',         'commodity', 'USD'),
    ('SI=F',      'Gümüş (vadeli)',              'commodity', 'USD'),
    ('BZ=F',      'Brent Petrol (vadeli)',       'commodity', 'USD'),
    -- Kripto (hafta sonu da işlem gördüğü için takvim farkını göstermek açısından ilginç)
    ('BTC-USD',   'Bitcoin / USD',               'crypto',    'USD');
