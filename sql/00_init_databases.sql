-- Airflow kendi iç bilgilerini (hangi görev ne zaman çalıştı vb.) ayrı bir veritabanında tutar.
-- Bunu şimdiden oluşturuyoruz çünkü bu klasördeki scriptler sadece veritabanı İLK kurulurken çalışır.
-- Faz 7'de Airflow'u eklerken veritabanını silip baştan kurmak zorunda kalmayalım.
CREATE DATABASE airflow;
