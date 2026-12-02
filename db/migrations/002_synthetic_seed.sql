INSERT INTO points (id, label) VALUES ('A', 'Demo Point A'), ('B', 'Demo Point B');

INSERT INTO families (id, point_id, household_size)
VALUES ('F001', 'A', 4), ('F002', 'A', 6), ('F003', 'B', 3), ('F004', 'B', 5);

INSERT INTO rounds (id, label, is_open) VALUES ('R001', 'Demo Round 1', true);

INSERT INTO stock (point_id, item_code, initial_quantity)
VALUES ('A', 'FOOD', 100), ('A', 'HYGIENE', 100),
       ('B', 'FOOD', 100), ('B', 'HYGIENE', 100);
