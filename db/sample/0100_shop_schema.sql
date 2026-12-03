-- サンプルDB: 小さなECサイト (shop スキーマ)
-- RAG 側から見た「利用者の既存DB」の役。rag スキーマとは独立している。

CREATE SCHEMA IF NOT EXISTS shop;

CREATE TABLE IF NOT EXISTS shop.category (
    id    int PRIMARY KEY,
    name  text NOT NULL
);
COMMENT ON TABLE shop.category IS '商品カテゴリ';

CREATE TABLE IF NOT EXISTS shop.product (
    id           int PRIMARY KEY,
    category_id  int NOT NULL REFERENCES shop.category (id),
    name         text NOT NULL,
    price_jpy    int NOT NULL,
    description  text NOT NULL
);
COMMENT ON TABLE shop.product IS '販売している商品';
COMMENT ON COLUMN shop.product.price_jpy IS '税込価格 (円)';

CREATE TABLE IF NOT EXISTS shop.customer (
    id      int PRIMARY KEY,
    name    text NOT NULL,
    region  text NOT NULL
);
COMMENT ON TABLE shop.customer IS '購入者';

CREATE TABLE IF NOT EXISTS shop.purchase (
    id           int PRIMARY KEY,
    customer_id  int NOT NULL REFERENCES shop.customer (id),
    product_id   int NOT NULL REFERENCES shop.product (id),
    quantity     int NOT NULL CHECK (quantity > 0),
    ordered_on   date NOT NULL
);
COMMENT ON TABLE shop.purchase IS '注文明細 (1注文1商品)';

CREATE TABLE IF NOT EXISTS shop.review (
    id           int PRIMARY KEY,
    product_id   int NOT NULL REFERENCES shop.product (id),
    customer_id  int NOT NULL REFERENCES shop.customer (id),
    rating       int NOT NULL CHECK (rating BETWEEN 1 AND 5),
    body         text NOT NULL,
    posted_on    date NOT NULL
);
COMMENT ON TABLE shop.review IS '商品レビュー (自由記述)';

CREATE TABLE IF NOT EXISTS shop.claim (
    id           int PRIMARY KEY,
    purchase_id  int NOT NULL REFERENCES shop.purchase (id),
    product_id   int NOT NULL REFERENCES shop.product (id),
    kind         text NOT NULL CHECK (kind IN ('破損', '初期不良', '誤配送', 'その他')),
    body         text NOT NULL,
    reported_on  date NOT NULL
);
COMMENT ON TABLE shop.claim IS '返品・クレーム (自由記述)';

CREATE TABLE IF NOT EXISTS shop.product_image (
    id          int PRIMARY KEY,
    product_id  int NOT NULL REFERENCES shop.product (id),
    claim_id    int REFERENCES shop.claim (id),
    uri         text NOT NULL,
    alt_text    text NOT NULL
);
COMMENT ON TABLE shop.product_image IS '商品写真と、クレームに添付された破損写真';
