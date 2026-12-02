# aid-distribution

نموذج لنقاط توزيع المساعدات. يشغّل هذا الإصدار خدمات Registry وDistribution وReport، ونسختين من Distribution خلف nginx. البيانات الأولية وهمية، وخدمة Registry تسجّل العائلات وتتيح البحث وتحميل قوائم النقاط. [خطة التنفيذ](docs/plan.md)

## التشغيل والتحقق

المتطلبات Docker مع إضافة Compose وبيئة حاويات Linux. شغّل الأوامر من جذر المشروع.

```sh
docker compose config --quiet
docker compose up
```

إذا عندك صور مبنية من نسخة سابقة من المشروع، استخدم `docker compose up --build` لتطبيق تغييرات الكود والترحيلات الجديدة.

في طرفية ثانية، استخدم `docker compose ps -a` للتأكد من جاهزية الخدمات. حاوية `bootstrap` تنتهي بحالة `Exited (0)` بعد تطبيق ملفات SQL بالترتيب. يعيد السكربت استخدام سجل الترحيلات عند التشغيل التالي.

| الخدمة | التوثيق | الجاهزية |
|---|---|---|
| Registry | [Swagger](http://127.0.0.1:8080/registry/docs) | [Health](http://127.0.0.1:8080/registry/health) |
| Distribution | [Swagger](http://127.0.0.1:8080/distribution/docs) | [Health](http://127.0.0.1:8080/distribution/health) |
| Report | [Swagger](http://127.0.0.1:8080/report/docs) | [Health](http://127.0.0.1:8080/report/health) |

لفحص البيانات الوهمية، اعرض النقاط والعائلات ثم أعد تشغيل PostgreSQL وكرّر القراءة بعد عودة الجاهزية.

```sh
docker compose exec postgres psql -U aid -d aid -c "SELECT * FROM points ORDER BY id"
docker compose exec postgres psql -U aid -d aid -c "SELECT * FROM families ORDER BY id"
docker compose restart postgres
docker compose ps
```

لفحص استقلال جاهزية التوزيع عن وسيط الرسائل، شغّل `docker compose stop rabbitmq` وافتح رابط Health للتوزيع. أعد تشغيل الوسيط بواسطة `docker compose start rabbitmq`. بيانات PostgreSQL وRabbitMQ وكاش Redis في وحدات تخزين مسمّاة. بوابة nginx مكشوفة على الجهاز المحلي فقط، وبيانات اتصال قاعدة البيانات والوسيط مخصصة للعرض المحلي.

## تسجيل العائلات

أرسل في Swagger إلى `POST /families` بيانات عائلة وهمية، مثل `{"id":"F005","point_id":"A","household_size":3}`. التسجيل الأول يعطي `201`، وإعادة المعرّف تعطي `409`. استخدم `GET /families/F005` للبحث، و`GET /families?point_id=A&limit=2` لقراءة الصفحة الأولى. أرسل `next_offset` في بارامتر `offset` لجلب الصفحة التالية. تنتهي القائمة عندما تكون القيمة `null`. [Swagger لخدمة Registry](http://127.0.0.1:8080/registry/docs)

شغّل `docker compose stop redis` وكرّر طلب القائمة للتحقق من استمرار القراءة من PostgreSQL، ثم أعد Redis بأمر `docker compose start redis`. التسجيل يغيّر نسخة كاش نقطة العائلة ضمن معاملة PostgreSQL نفسها، وتنتهي صلاحية الصفحات القديمة بعد خمس دقائق.

## تسجيل التسليم والمزامنة

استخدم الدورة الوهمية `R001` والعائلة `F001` والنقطة `A` في تجربة التسجيل. أرسل هذا الطلب إلى `POST /handouts` مع UUID في الهيدر `Idempotency-Key`. [Swagger لخدمة Distribution](http://127.0.0.1:8080/distribution/docs)

```json
{
  "family_id": "F001",
  "point_id": "A",
  "round_id": "R001",
  "items": [{"code": "FOOD", "quantity": 1}],
  "ts": "2026-11-24T10:00:00+02:00",
  "local_seq": 1
}
```

- الطلب الأول يعطي `201` مع `handout_id`. تكرار الجسم والمفتاح يعطي `200` ومعرّف التسليم نفسه.
- إرسال طلب آخر لنفس العائلة والدورة بمفتاح مختلف يعطي `409` بسبب `already_received`. إعادة المفتاح بعد تغيير الجسم تعطي `409` بسبب `idempotency_key_reused`.
- `POST /sync` يستقبل `{"items":[{"key":"<UUID>","handout":{...}}]}` حتى 25 عنصرًا في دفعة، بنفس حقول طلب التسليم أعلاه. أرسل العناصر بترتيبها المحلي. النتائج حسب الترتيب المرسل هي `created` أو `replayed` أو `conflict` أو `invalid`. لو ظهر `503` أعد إرسال الدفعة بالمفاتيح نفسها، لأن بعض عناصرها قد تكون حُفظت.
- `GET /rounds/current` يعرض الدورة المفتوحة، و`GET /handouts?round_id=R001` يعرض تسليماتها. المزامنة تقبل تسليمًا محفوظًا محليًا لدورة معروفة حتى بعد إغلاقها. التسجيل المباشر الجديد يشترط دورة مفتوحة.

قيد PostgreSQL الفريد يحسم التعارض بين النقطتين، وقفل المعاملة على مفتاح الإعادة ينسّق طلبات الإعادة بين النسخ. يستدعي Python دالة `write_handout` بعبارة SQL واحدة، فتحفظ سجل التسليم ونتيجة المفتاح وحدث `handout.recorded` في المعاملة نفسها. يسجّل `/sync` حدث `handout.conflict` مرة واحدة لكل محاولة متعارضة، ومرحلة التقارير تقرأ الأحداث من جدول `outbox`. [عزل معاملات PostgreSQL](https://www.postgresql.org/docs/current/transaction-iso.html) · [أقفال المعاملات](https://www.postgresql.org/docs/current/explicit-locking.html)

## المخزون وتقارير الدورات

يقرأ `outbox-relay` الأحداث المعلّقة وينشرها في طابور RabbitMQ دائم. يعلّم الحدث منشورًا بعد تأكيد الوسيط. يحدّث `report-worker` المخزون وملخص الدورة في معاملة تحمل معرّف الحدث، ثم يرسل ACK. نتيجة التقرير قد تتأخر عن نتيجة التسجيل خلال الانقطاع. [تأكيد النشر وإقرار الاستهلاك في RabbitMQ](https://www.rabbitmq.com/docs/confirms)

- يعرض `GET /stock/A` المخزون الابتدائي والمصروف والمتبقي لكل مادة، ويظهر العجز في `shortage_quantity`.
- يعرض `GET /reports/round/R001` عدد التسليمات المقبولة لكل نقطة وتعارضات المزامنة. يظهر تعارض النقطة الثانية للمراجعة دون خصم مخزونها.
- لفحص توقف الوسيط شغّل `docker compose stop rabbitmq` وسجّل تسليمًا لعائلة لم تستلم في الدورة. تأكد من قبول الطلب ومن بقاء التقرير على قيمته السابقة. أعد الوسيط بأمر `docker compose start rabbitmq` وتحقق من تحديث التقرير.
- لفحص توقف الاستهلاك شغّل `docker compose stop report-worker`، وسجّل تسليمًا آخر. يمكن متابعة عدد الرسائل الجاهزة بالأمر `docker compose exec rabbitmq rabbitmqctl list_queues name messages_ready`. أعد المستهلك بأمر `docker compose start report-worker` وتحقق من تحديث التقرير. [Swagger لخدمة Report](http://127.0.0.1:8080/report/docs)

## عميل نقطة التوزيع

ثبّت تبعيات العميل على جهاز النقطة وشغّله من جذر المشروع. يختار `--db` ملف SQLite مستقلًا لكل نقطة، و`--base-url` عنوان البوابة. العنوان الافتراضي `http://127.0.0.1:8080`.

```sh
python -m pip install -r point_client/requirements.txt
python -m point_client --point A --db point-A.sqlite3 refresh
python -m point_client --point A --db point-A.sqlite3 find F001
python -m point_client --point A --db point-A.sqlite3 record F001 --item FOOD=1 --offline
python -m point_client --point A --db point-A.sqlite3 pending
python -m point_client --point A --db point-A.sqlite3 sync
python -m point_client --point A --db point-A.sqlite3 status
```

شغّل `refresh` أثناء الاتصال لتنزيل الدورة الحالية وقائمة العائلات. عند تسجيل التسليم يحفظ العميل العملية أولًا في SQLite بمفتاح ثابت. يحاول الإرسال فورًا، أو يحفظها محليًا فقط مع `--offline`. إذا تعذّر الاتصال، تظهر كـ`pending` حتى بعد إغلاق العميل. عند عودة الاتصال شغّل `sync` لإرسال العمليات مرتبةً في دفعات من 25 عنصرًا. يبيّن `status` التسليمات المتزامنة `synced` والتعارضات `conflict` والمدخلات المرفوضة `invalid` مع السبب حيث يتوفر.

لتجربة التعارض، استخدم عائلة جديدة لم يُسجّل لها تسليم في هذه الدورة. حضّر النقطة B في ملف SQLite مختلف عبر `refresh` و`fetch-family F001` قبل الانقطاع لتنزيل العائلة المشتركة. سجّل تسليمها أوفلاين على A وB، ثم زامن النقطتين وتحقق من وجود عملية مقبولة مركزيًا وعملية متعارضة في الحالة المحلية للنقطة الثانية. [معاملات SQLite](https://docs.python.org/3/library/sqlite3.html) · [المهل في HTTPX](https://www.python-httpx.org/advanced/timeouts/) · [إعادة المحاولة في Tenacity](https://tenacity.readthedocs.io/en/stable/api.html)

## فحص ملفات المشروع

```sh
python -m pip install PyYAML
python -m unittest discover -s tests -v
```

لتشغيل اختبارات Registry الإضافية ثبّت `requirements.txt` و`httpx` و`fakeredis` بجانب PyYAML، واضبط `RUN_REGISTRY_CONTRACT_TESTS=1` و`REGISTRY_TEST_DATABASE_URL` على قاعدة PostgreSQL محلية للاختبار. تنشئ اختبارات قاعدة البيانات مخططًا مؤقتًا خاصًا بكل اختبار وتحذفه بعد انتهائه. استخدم أمر الاختبار نفسه.

لتشغيل اختبارات Distribution اضبط `DISTRIBUTION_TEST_DATABASE_URL` على قاعدة PostgreSQL محلية للاختبار، مع تثبيت `requirements.txt` و`httpx`، ثم استخدم أمر الاختبار نفسه.

لتشغيل اختبارات Report اضبط `REPORT_TEST_DATABASE_URL` على قاعدة PostgreSQL محلية للاختبار. تختبر PostgreSQL فعليًا وتحاكي تأكيدات RabbitMQ ورفض النشر وإعادة التسليم.

لتشغيل اختبارات عميل النقطة ثبّت `point_client/requirements.txt` ثم استخدم أمر الاختبار نفسه. تختبر SQLite فعلية وتحاكي حالات الاتصال وردود API.

## تجارب الأداء والأعطال

استخدم قاعدة بيانات عرض مخصصة. ينشئ الاختبار عائلات وهمية ويضيف عمليات تسليم فعلية إلى بيانات العرض.

```sh
docker compose -f docker-compose.yml -f experiments/docker-compose.experiments.yml up --build -d
python -m pip install -r point_client/requirements.txt
python -m experiments.run
python -m experiments.run --planning-only --duration 30
```

لقياس E1 بمولّد Locust، شغّل التكوين العادي بأمر `docker compose up -d` على قاعدة بيانات العرض الوهمية، ثم نفّذ الأوامر التالية. يبقى عدد العملاء الافتراضي 50 ومدة القياس 120 ثانية.

```sh
python -m pip install -r point_client/requirements.txt -r experiments/requirements-locust.txt
python -m experiments.normal_load
```

يقيس E1 الحمل العادي بـ50 مستخدمًا لمدة 120 ثانية. يضيف E2 تأخير 500 ملّي ثانية مع تفاوت 100 ملّي ثانية إلى ردود PostgreSQL عبر Toxiproxy. يوقف E3 نسخة التوزيع الأولى أثناء الحمل ويعيد تشغيلها في النهاية. يحجب Toxiproxy رد E4 ويقطع الاتصال بعد التحقق من إيصال PostgreSQL، ثم يعيد العميل الطلب بالمفتاح نفسه. يختبر E5 إعادة الاتصال لنقطتين سجّلتا العائلة نفسها. يحفظ السكربت بيانات كل محاولة وملخص `p50` و`p95` في `experiments/results`. يحتوي المجلد على القياسات الأصلية على Windows و[نتائج Docker السابقة](experiments/results/docker-linux).

في النسخة المحسّنة على Docker، نجح 300 من 300 طلب عند 10 طلبات بالثانية وكان `p95` ‏34.54 ملّي ثانية. في [اختبار Locust](experiments/results/docker-locust) بـ50 عميلًا متزامنًا لمدة دقيقتين، سُجّلت 14,154 محاولة و4 أخطاء أُعيدت محاولتها، وكان `p95` ‏903.46 ملّي ثانية، فوق هدف 500 ملّي ثانية. [توثيق Locust FastHttpUser](https://docs.locust.io/en/stable/increase-performance.html)

باستخدام HTTPX وتمرير اتصالات قاعدة البيانات عبر Toxiproxy، انخفض `p95` لـE1 من 1,721.15 إلى 1,216.58 ملّي ثانية. نجحت جميع المحاولات الـ7,776 في التشغيل الجديد. سجّل E3 خطأً واحدًا من 682 محاولة في فترة توقف إحدى النسختين. [ملفات التشغيل المحسّن](experiments/results/docker-linux-optimized)

## ملفات التسليم

- [المعمارية والتسلسل](docs/architecture.md)
- [جداول الـAPI والأحداث](docs/api.md)
- [المقترح](submission/Project_Proposal.pdf)
- [التقرير النهائي](submission/Technical_Report.pdf)
- [الفيديو](submission/Demo.mp4)
- [شرائح العرض](submission/Presentation.pdf) و[توقيت العرض الحي](docs/presentation.md)
- [ملخص النتائج](experiments/results/summary.json) و[القياسات الخام](experiments/results/requests.csv)

يمكن إعادة إخراج ملفات PDF من مصادر Markdown والنتائج بواسطة `python -m scripts.render_submission` بعد تثبيت المكتبات باستخدام `python -m pip install "reportlab[shaping]>=4.4.9"`. عند الحاجة، اضبط `AID_ARABIC_FONT` على مسار خط TrueType يدعم العربية.

## مراجع التنفيذ

- [ترتيب التشغيل وفحوص الجاهزية في Compose](https://docs.docker.com/compose/how-tos/startup-order/)
- [تهيئة FastAPI خلف البوابة](https://fastapi.tiangolo.com/advanced/behind-a-proxy/)
- [إعادة حل أسماء خدمات nginx](https://nginx.org/en/docs/http/ngx_http_upstream_module.html#resolve)
- [صورة Toxiproxy](https://github.com/Shopify/toxiproxy/pkgs/container/toxiproxy)
- [اتصالات redis-py والمهل](https://redis.readthedocs.io/en/stable/connections.html)
- [معالجة المعرّفات المكررة في PostgreSQL](https://www.postgresql.org/docs/current/sql-insert.html)
- [تجميع اتصالات PostgreSQL](https://www.psycopg.org/psycopg3/docs/advanced/pool.html)
- [مرجع Toxiproxy](https://github.com/Shopify/toxiproxy/tree/v2.12.0)
