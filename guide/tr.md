# UnityTranslator kullanım rehberi

## Çalışma alanı

Sol menü hazırlık, çeviri/inceleme ve çıktıları gruplar. Ayırıcıları sürükleyerek kayıt listesini ve etiketli kaynak/çeviri editörlerini boyutlandırın. Alt alanda **Metin karşılaştırma** ile **Bağlam ve kontroller** arasında geçiş yapın; kontrol uyarıları görünür kalır. Geçmiş, yeni aday, çoğul düzenleme ve taslak kaldırma **Kayıt işlemleri** menüsündedir. Sayfa/filtre/proje kapsamındaki işlemler **Toplu işlemler** menüsünde, mevcut önizleme ve onay adımlarıyla sunulur. Kaydetme ve insan onayı ayrı adımlardır. Küçük pencerelerde formlar kaydırılır (en az 900 × 740).

## Doğrulanmış diyalog bağlamı

Pilot hazırlanırken model isteğinden önce kayıt/bağlam hazırlığı gösterilir. Büyük projelerde ilk bağlam doğrulaması biraz sürebilir. İptal hazırlığı güvenle durdurur; kapatma güvenli temizliği bekler. Projeyi yeniden oluşturmak yerine kayıtlı pilotu Devam et ile sürdürün.

Gelişmiş model ayarlarındaki **Doğrulanmış komşu replikleri kullan** seçeneği varsayılan olarak kapalıdır. Desteklenen Ren’Py bölümlerinde kaynak sırasını gösterir; hedefin önceki ve sonraki en fazla ikişer kaynak repliğini modele referans verir. Seçimler, koşullar, atlamalar, çağrılar, bilinmeyen sözdizimi ve dosya sınırları pencereyi keser; şablonlarda yalnızca aynı bloktaki replikler bağlanır. Unity terim tabloları ve sırası kanıtlanmayan kaynaklar ayrı çevrilir. İncelemede gösterilen referanslar istek bütçesine göre azalabilir. Mod değişikliği eşleşen incelenmiş bir pilot gerektirir. Mevcut işler, çeviriler, taslaklar ve onaylar korunur; doğallık artışı garanti edilmez.

## Krypta FM metinleri

Eşleşen Krypta FM sürümünde kaynak `en`, hedef `tr` seçin. Profil 2; 34 TextAsset ve bir günlük dizisinden 449 alanı kapsar. İki kaynak ile profil dışı arayüz/görsel metinleri kapsanmaz. Önceki kimlikler ve onaylar korunur.

Çevirileri inceleyip onayladıktan sonra oyunu kapatın. **Oyuna uygula** bölümünde iki yeni dosyanın (`winhttp.dll`, `doorstop_config.ini`) planını hazırlayıp inceleyin ve kurulumu onaylayın. Deneysel çalışma zamanı ayrı projede kalır; özgün oyun dosyaları değiştirilmez. Ekleri aynı projeden kaldırın. Metin çıktısı kurulum paketi değildir; paylaşılabilir kurulum ZIP’i eşleşen Krypta en→tr sürümünü de destekler. Alıcı ZIP’i ayrı klasöre çıkarır, Kur.cmd ile oyun klasörünü seçer, dosya planını inceleyip INSTALL yazar. Kaldir.cmd yalnızca değişmemiş, pakete ait ekleri kaldırır. Taşınabilir kurulum/kaldırma sentetik olarak test edilmiştir; bu birleşimin ayrıca oyun içi kontrolü ertelenmiştir. Başlangıç/menü, ayarlar, oynanışa geçiş, duraklatma ve altyazılar gözlemlendi. Diğer ekranlar, dil geçişi ve metin yerleşimi elle kontrol edilmelidir; uzun bir ayar etiketi açıklamasıyla çakışabilir.

## Kurulum ve dil seçimi

Windows x64 uygulama ZIP’inin **tamamını** ayrı bir klasöre çıkarıp
`UnityTranslator.exe` dosyasını açın. Hazır paket Python gerektirmez. Kaynaktan çalıştırmak için:

```powershell
uv sync --locked --extra ui
uv run --extra ui unitytranslator gui
```

Varsayılan arayüz dili İngilizcedir. **Help** yanındaki **Language** menüsünden Türkçe
veya diğer dilleri seçin; seçim uygulama yeniden açılınca etkinleşir.
Arayüz dili, projenin kaynak/hedef dilini değiştirmez.

## Çeviri

1. **Proje:** oyun klasörünü ve ondan ayrı bir çalışma klasörünü seçin. Kaynak ve hedef
   dil kodlarını belirleyin. Mevcut çalışmaya **Kayıtlı proje aç** ile devam edin.
2. **Metinler:** salt okunur taramayı çalıştırın, desteklenen kaynağı seçip metinleri çıkarın.
   Metin çıkarma ve oyuna uygulama desteği ayrı değerlendirilir.
3. **Model:** LM Studio veya llama-server’ı açıp modeli kendiniz yükleyin. Yerel adresi
   ve model kimliğini girip bağlantıyı test edin. Uygulama sunucuyu/modeli başlatmaz.
   Test, geçen süreyi ve yanıt hızını gösterir; isterseniz iptal edebilirsiniz.
4. **Sözlük:** isteğe bağlı korunacak adlar, tercih edilen terimler ve üslup ekleyin.
5. **Çeviri:** önce temsilî pilotu çalıştırıp inceleyin, sonra toplu işe geçin. Sunucunuza
   göre 1–36 paralel istek seçin. Pencere küçültülünce çeviri sürer. Duraklatma yeni
   istekleri durdurup devam edenleri bekler; iptal istemci görevlerini keser.
   Uygulamayı kapatmak veya başka proje açmak çalışan işi duraklatır; işi açıkça sürdürün.
   Model sunucusu erişilemez kalırsa iş, kayıtların deneme hakkını harcamadan duraklar.
   Ren'Py arayüz metinlerindeki `%d`, `%s` veya `%(name)s` yer tutucuları ve
   `{shake}…{/shake}` gibi eşli özel metin etiketleri değiştirilmeden korunmalıdır;
   eski projelerde bu denetimler `--format-rules renpy-text-v3` ile yeniden çıkarılarak
   açılır.
   Oyunun kaydettiği `{energy=-5}` gibi kendi kendini kapatan özel etiketler de
   değiştirilmemelidir. Yeni projeler bunları denetler; eski projelerde bu denetim
   `--format-rules renpy-text-v4` veya **Metinler** sayfasındaki
   **Bu çıkarmada Ren'Py metin kurallarını renpy-text-v4 sürümüne yükselt** ile açılır.
   Bitmemiş çeviri işleri varsa program bunları listeler ve yalnızca siz onaylarsanız,
   çıkarma kaydedilirken iptal eder. Çıkarma sürerken **Metinler** sayfası o anki adımı
   (okuma, doğrulama, karşılaştırma, yazma) ve ilerlemesini gösterir.
   Bu yükseltmeden sonra toplu iş için yeni bir pilotun incelenmesi gerekir.
6. **İnceleme:** kaynakla çeviriyi karşılaştırın, düzeltmeleri kaydedip ayrıca onaylayın.
   Taslak kaydı onay değildir. Sayfa onayı yalnızca o sayfadaki seçilmiş uygun kayıtları
   kapsar. **Bütün çevirileri onayla** için önce sayı/uyarıları kabul edin; ikinci adımda
   gösterilen ifadeyi aynen yazıp son düğmeye basın. İki adımda da vazgeçebilirsiniz.
   Taslaklı ve biçim hatalı kayıtlar dışarıda kalır; liste değişirse işlem durur.

Yeni Ren'Py çıkarmaları `mc.name "…"`, `girls[0] "…"` veya `e"…"` şeklinde yazılan konuşmacıları ve fazladan boşluk içeren `call … from` veya `label` satırlarını da okur. Mevcut projeler, siz tekrar çıkarma yapana kadar önceki okumalarını korur; mevcut kayıt kimlikleri, çeviriler ve onaylar korunur.

**Sözlük** > **Sabit denetim işaretleri**, oyun kodunun görüntülenen metinde test ettiği ` (disabled)` ile biten bir menü seçeneği gibi sabitleri korur. **Doğrulanmış kaynaklarda aday bul**, oyunu çalıştırmadan bunları kod kanıtlarıyla listeler; her satırı kontrol edin, ardından kaydedin. Model, kaydedilmiş bir işareti değiştiremez, taşıyamaz, silemez veya ekleyemez ve bu tür çeviriler onaylanamaz veya dışa aktarılamaz. İşaretleri kaydetmek yeni bir incelenmiş pilot gerektirir.

**Sözlük** > **Yalnızca görünüm etiketleri**, bir menü seçiminin altındaki kırmızı bir gereksinim satırı gibi, yalnızca metnin rengini veya boyutunu değiştiren oyunun özel Ren'Py metin etiketlerini listeler. Diğer özel etiketler bir inceleme ipucu ekler, çünkü bir etiket çevrelediği kelimeleri değiştirebilir. **Kaynaklarda özel etiketleri bul**, oyunu çalıştırmadan projenin kayıtlarındaki özel etiketleri sayar; yalnızca kelimeleri asla değiştirmeyen etiketleri tutun, ardından kaydedin. Kaydedilen etiketler korunmaya ve denetlenmeye devam eder; yalnızca inceleme ipuçları yeni çeviriler için artık gösterilmez.

**Sözlük** > **Terimler** bölümünde **Geçerli olduğu metin** sütunu bir terimi tüm metinlerle, **Arayüz ve menüler** ile, **Arayüz etiketleri (metnin tamamı)** ile (görünen metnin tamamı terim olmalıdır; böylece Save, Save düğmesiyle eşleşir ama Save money seçeneğiyle eşleşmez) ya da **Diyalog ve anlatım** ile sınırlar. Kapsamı dışında kalan bir terim modele gönderilmez ve eksik sözlük terimi olarak da bildirilmez. **Şablon uygula…**, projenin dil çifti için başlangıç sözlüğü ve üslubu sunar; örneğin İngilizceden Türkçeye çeviri için **Türkçe yetişkin görsel roman**. Önizleme eklenecek terimleri, sizin kayıtlarınızla çakışmaları (sizin kayıtlarınız her zaman korunur) ve üslup metinlerini listeler; etkilenmiş olarak işaretlenecek kayıtları da sayar. Ayrıca her üslup metninin son işinizin ayarlarıyla bir istekte ne kadar yer bıraktığını gösterir ve uzun kayıtlar başarısız olabilecekse uyarır. Uygulamak, diğerleri gibi düzenleyebileceğiniz yeni sözlük ve üslup sürümleri oluşturur; **Önceki sözlüğe/üsluba dön** şablonun son uygulanmasından önceki sürümleri yeniden seçer ve neyin değişeceğini listeler; başka bir sözlük ya da üslup kaydetmek veya geri yüklemek bu seçeneği kaldırır. Kapsamı sınırlı terimler içeren bir sözlük, uygulamanın bu sürümünü veya daha yenisini gerektirir.

Bekleyen kayıtlar birbirinin metnini tekrar ediyorsa, **Toplu çeviriyi başlat** her tekrar grubu için modele tek bir kayıt gönderebilir. Kuyruğa alınmış her kayıt tamamlandığında, diğerleri onun uyarısız çevirisini onaylanmamış bir çeviri belleği adayı olarak alır; iptal edilen bir iş aday sunmaz. **Çeviri belleğini yeniden kullan** da ifadeler arasında konuşmacıya göre eşit Ren'Py satırlarını eşleştirebilir. Hız ve kalan süre gerçekte geçen süreye göre hesaplanır.

## Yedekleme, kurulum ve paylaşım

**Dışa aktar** bölümünden JSON veya proje veri yedeği oluşturun. Desteklenen oyunda
oyunu kapatıp **Oyuna uygula** bölümünde planı hazırlayın, yeni dosyaları inceleyip
kurulumu ayrıca onaylayın. Oyunu kendiniz açıp karakterleri, taşmaları ve anlamı kontrol
edin. Uyumluluk deneyseldir; otomatik kontroller kalite garantisi değildir.

Ekleri kuran projeden kaldırın. Çakışan `winhttp.dll`/`doorstop_config.ini` dosyalarını
körlemesine silmeyin ve özgün envanteri sıfırlamayın. Eski projeyi açıp sahiplik denetimli
kaldırmayı kullanın. [Geliştirici düzeltme rehberi](../docs/installation.md).

Paylaşılabilir ZIP onaylı çevirileri ve gerekli çalışma bileşenlerini içerir. Arkadaşınız
ZIP’i çıkarıp `Kur.cmd` ile eşleşen oyun klasörünü seçer; `Kaldir.cmd` sahipliği/hash’i
eşleşen ekleri kaldırır. Model veya UnityTranslator gerekmez. Lisans/kaynakları koruyun.
Bütün Unity oyunları desteklenmez; bazı teknik tanılar özgün dilinde kalabilir.


Oyun çevirisinde kaynak ve hedef dil, arayüz dilinden bağımsızdır. Japonca için ja, İtalyanca için it, Brezilya Portekizcesi için pt-BR yazın; başka dil kodları da girilebilir. Kaynak dil oyunda bulunmalıdır; eksik veya belirsiz dil sütunları reddedilir. Model dil çiftini desteklemelidir. Mevcut projelerin dilleri, onayları ve özel üslupları korunur; eski dile özel üslup kurallarını gözden geçirin. Dağıtımdan önce küçük bir yamada yazı tiplerini, sağdan sola düzeni ve çoğul biçimlerini kontrol edin. İngilizce de hedef olabilir.

Gelişmiş model ayarlarında, "Model muhakemesi" modelin düşünme adımını kontrol eder. "Sunucu varsayılanı", sunucunun davranışını korur. "Uyarlanabilir bütçe (llama.cpp)", modelin her bir kayıtla orantılı olarak düşünmesine olanak tanır: kısa arayüz metni küçük bir düşünme bütçesi alırken, uzun metin ve doğrulanmış komşu diyalog daha fazlasını alır. Bu, muhakemeyi "Kapalı" konuma getirmeden işleri çok daha hızlı hale getirebilir. "Kapalı", LM Studio ve llama.cpp için düşünmeyi devre dışı bırakır ve bağlama bağlı metinler için kaliteyi düşürebilir. Destek, yüklenen modele ve sunucuya bağlıdır; desteklenmeyen bir seçenek işi durdurabilir. Pilot raporu, modelin ne kadar muhakeme yaptığını gösterir. Bu ayarı değiştirmek, eşleşen incelenmiş bir pilot gerektirir.

## Ren'Py çevirisi

Metinler sekmesinde motoru seçip tarayın. `game/tl/<dil>/*.rpy` şablonlarından biri
aynı dil klasörünün tamamını okur. Özgün `.rpy`, doğrulanmış `_ren.py` ve kaynak betik
içeren RPA-3.0 girdileri, Ren'Py 8.1.2 ve 8.3.6 ile karşılaştırılan kaynak davranışı
sözleşmeleriyle denetlenir; sürüm numarası tek başına destek sağlamaz. Büyük kümeler
ve çakışmayan gevşek dosya/arşiv birleşimleri desteklenir; aynı yol veya kaynak taban
adındaki çakışmalar reddedilir. Tek satırlı diyaloglar, karakter ve geçici `@`
nitelikleri, `nointeract`, açık `_()` anahtarları ve seçim/menü başlıkları kapsanır.
Menü konuşması seçeneklerden önce gelmeli ve başlıklarla karışmamalıdır. Voice/nvl
grupları, çok satırlı diyalog, dinamik metin, yalnızca derlenmiş betikler ve görsel
yazıları kapsam dışındadır; bildirilen eksikleri kontrol edin. Oyun kodu çalıştırılmaz.
Büyük dışa aktarımlar numaralı dosyalara bölünebilir; çıktı ağacını bir arada tutun.

Kurulum ZIP'leri Ren'Py `8.1.2.23090503` (biçim 3) veya eşleşen bir çalışma zamanı ailesi (biçim 4, aşağıda) gerektirir; özel depo, yapay zekâ araçları veya kimlik bilgisi metaverileri kopya paketlemeyi durdurur.

Mevcut model, pilot, taslak ve insan incelemesi akışını kullanın. Şablondaki eski
çeviriler geçmişte salt okunur gösterilir; otomatik onaylanmaz. İncelemede kaynak
üyesi, satır, yerel blok ve konuşmacı görünür. İnsan onayından sonra hedef dil için
`turkish` gibi açık bir Ren'Py tanımlayıcısı girin; `tr` otomatik eşlenmez.
Önce taslakları tamamlayın veya kaldırın. Yerel dosya dışa aktarma, onaylı metinleri
ve kapsam manifestini proje içinde hazırlar. Onaysız anahtarlar atlanır; aynı global
anahtarın çelişen onaylı çevirileri dışa aktarmayı durdurur.

**Ren'Py kurulum ZIP'i oluştur**, tek kök oyun EXE'si olan eşleşen sürüm için onaylı çevirileri paketler. ZIP'i oyun klasörü dışında çıkarıp `Install.cmd` çalıştırın. Özgün oyun klasörünü bir kez seçin, yeni dosya planını inceleyip `INSTALL` yazın. Oyun bütünüyle kopyalanmaz; mevcut dosyalar değiştirilmez. Çakışma varsa işlem durur. Yalnızca çeviri dosyaları, `Play-Translated.cmd` ve küçük sahiplik kayıtları eklenir. Özgün dosya yedeği gerekmez.

8.1.2 dışındaki sürümler, yalnızca Ren'Py motorları uygulamayla gelen bir çalışma zamanı ailesiyle eşleşirse biçim 4 ZIP alır; Dışa Aktar sayfası ZIP oluşturulmadan önce aileyi ve kanıt durumunu gösterir. Mevcut aileler yalnızca statik kanıta sahiptir; bu nedenle kurulum, oyun klasörünün tam bir kopyası üzerinde bir pilottur: önce `Install.cmd -GameFolder "<kopya>" -ReviewOnly` ile inceleyin (hiçbir şey yazılmaz ve klasör seçimi açılmaz), ardından `Install-Pilot.cmd` çalıştırın, kopyayı seçin ve `PILOT` yazın. Özgün oyuna dokunmayın. Motor denetimleri eşleşirse ve hiçbir oyun betiği onunla çakışmıyor ya da kendi varsayılan veya sabit dilini belirlemiyorsa ZIP küçük ve sabit bir dil seçicisi de ekler: oyunda Alt+L çevrilmemiş özgün betik dili ile çeviri arasında geçiş yapar (oyunla gelen başka bir çeviriye değil) ve Ren'Py seçimi normal başlatmalar için hatırlar. Alt+L yalnızca motor kaynak koduna dayanır ve henüz çalışan bir oyunda denenmemiştir. `Play-Translated.cmd`, Ren'Py oyunu her yeniden başlattığında (başlangıç, ana menüye dönüş, oyunun sonu), her yüklemeden sonra ve sahne tekrarında çeviriyi yeniden seçer; özgün dil için ayrı bir başlatıcı yoktur. `Remove.cmd` öncesinde Alt+L ile özgün dile dönün ve oyunu kapatın. `Remove.cmd -GameFolder "<kopya>" -ReviewOnly` kaldırma planını hiçbir şey yazmadan gösterir; yalnızca `unowned_compiled_sidecars` altında listelenen `.rpyc` dosyalarını silin, `game/unitytranslator_language_selector.rpyc` de bunlara dahildir. Çeviri klasöründe değiştirilmiş veya bilinmeyen dosyalar kaldıkça kaldırma işlemi dil seçicisini korur, böylece Alt+L çalışmaya devam eder; bu dosyalar gidince `Remove.cmd` komutunu yeniden çalıştırın. Dışa Aktar sayfası seçici eklenmediğini söylüyorsa o kopyanın normal başlatmaları `Remove.cmd` yamayı kaldırana kadar çeviriyi korur; oyunun sabit bir dil belirlediğini söylüyorsa normal başlatmalar bunun yerine oyunun dilini kullanabilir ve `Play-Translated.cmd` yine çeviriyi seçer. Diğer sürümler gerekçesiyle reddedilir.

Oyunun klasöründeki `Play-Translated.cmd` çevrilmiş dili seçer. Normal oyun kayıtları kullanılır. Oynarken kayıtlar, önbellekler, loglar ve derlenmiş dosyalar normal şekilde değişebilir; kaldırma eski oyun ilerlemesini geri yüklemez.

ZIP'i `Remove.cmd` için saklayın. Oyunu kapatıp aynı oyun klasörünü seçin. Yalnızca değişmemiş, makbuzla sahipliği doğrulanmış ekler kaldırılır; değiştirilmiş/bağlı/bilinmeyen dosyalar ve denetim kayıtları korunur. Ren'Py çeviriye veya dil seçicisine ait `.rpyc` yan dosyaları oluşturmuşsa hiçbir yama dosyası silinmeden işlem durur ve bu dosyaları adlarıyla gösterir: yalnızca bu yan dosyaları elle inceleyip kaldırın ve yeniden deneyin. Oyunun diğer `.rpyc` dosyalarını silmeyin. Eski ZIP'ler önceki tam kopya yöntemini kullanmaya devam eder.

Oyun veya AIO güncellemesinden sonra mevcut ZIP artık eşleşmez: ZIP dil seçicisi eklediyse Alt+L ile özgün dile dönüp oyunu kapatın, eski yamayı kendi `Remove.cmd` dosyasıyla kaldırın, oyunu güncelleyin, metinleri yeniden çıkarıp inceleyin, ardından yeni bir ZIP dışa aktarıp kurun; alıcı denetimleri değişmiş oyunu reddeder (biçim 4 ZIP'e bağlı oyun girdisi hash'lerini, biçim 3 sürüm envanterini karşılaştırır).

Güncellemeden sonra yeniden çıkarma yaptığınızda daha önce okunan betik dosyaları silinmişse veya okunamıyorsa program hiçbir şey kaydetmez, dosyaları listeler ve sorar. Soru, etkin listeden çıkacak bütün kayıtları sayar; başka dosyalarda artık güvenle eşleştirilemeyen satırlar da buna dahildir. Çevirileri projede kalır ve metin yeniden okunabildiğinde geri gelir. İncelenmiş pilot, kayıtların en fazla %5'i yeni veya değişmiş olduğu sürece geçerli kalır; sayıyı toplu iş notu gösterir. Doğrulanmış komşu diyalog kullanan ve güncellemeden önce hazırlanmış bir iş sürdürülemez: iptal edip yeni bir toplu iş başlatın; biten çeviriler korunur. Diğer işler sürdürülebilir ve kaynağı değişen kayıtları atlar. Projenin ilk bağlandığı dosya veya arşiv (ilk çıkarmada ada göre ilk sıradaki) eksikse geri gelene kadar çıkarma reddedilir.

CLI: `export-renpy-zip --game ... --project ... --language turkish`.

Dışa Aktar sayfasındaki **Oyun yazı tiplerini denetle**, oyun klasöründeki ve arşivlerindeki yazı tipi dosyalarında bulunmayan güncel çeviri karakterlerini ve hedef dilin olağan harflerini, ayrıca bu dosyaların adının geçtiği betik satırlarını listeler; yalnızca dosyaları okur ve oyunun hangi yazı tiplerini kullandığını bilemez. Yazı tiplerini değiştirme henüz desteklenmiyor; yazı tipleri, taşmalar ve diğer sahneler oyunda ayrıca incelenmelidir.

Pilot raporu işi hâlâ çalışıyor gösteriyorsa iş durduktan sonra raporu yenileyin. Gerekli örneklemin tamamı denenmiş ve tamamlanan sonuçlar varsa iptal edilmiş pilot da değerlendirilebilir. Değerlendirme aynı ayarlar ve kaynaklar için toplu işi açar; çevirileri onaylamaz.

Pilot incelemesinden sonra kaydettiğin sözlük/üslup değişiklikleri, yeni pilot gerektirmeden yeni isteklere uygulanır. Devam eden istekler gönderildikleri kurallarla tamamlanır; mevcut çeviriler değişmez. Etkilenen kayıtları inceleyip gerekirse ayrıca yeniden çevir. İncelenmiş pilot ayarlarını kullan, güncel sözlük/üslubu koruyarak model ve üretim ayarlarını geri getirir.

İnceleme ekranındaki Sayfadaki kayıtları yeniden çevir, açık filtreli sayfadaki en fazla 200 kaydı güncel model ayarları ve kayıtlı sözlük/üslupla ortak çeviri kuyruğuna gönderir. Ayarlarla eşleşen incelenmiş pilot gerekir. Taslaklı ve işlenmekte olan kayıtlar dışarıda kalır. Onaylı metin seçili kalır; yeni adaylar geçmişte görünür. İlerleme için Çeviri sekmesi açılır.

İnceleme ekranındaki **Toplu işlemler**, kaynakla birebir aynı dolu çevirileri onaylar veya boş çevirileri Bekliyor durumuna alır. İki işlem de mevcut filtrelere uyan tüm sayfaları kapsar; onaydan önce sayı ve örnekler gösterilir. Tüm projeyi kapsamak için filtreleri temizleyin. Taslaklı, kuyrukta/işlenmekte olan ve onaylı kayıtlar dışarıda kalır. Kaynakla aynı cümle hâlâ çevrilmemiş olabilir; onay sizin açık kararınızdır. Boşları beklemeye almak geçmişi korur ve modele istek göndermez; ardından Çevir sekmesinden mevcut pilot inceleme koşuluyla toplu iş başlatın.

Boş çevirileri Bekliyor durumuna alırken, duraklatılmış işlerin kuyruklarında bekleyen kayıtlar da seçilebilir. Önizleme bunların sayısını gösterir; kayıt sürümü değiştiği için eski işler devam ettirildiğinde bu girdiler atlanır. İş ve deneme geçmişi korunur. Diğer kuyruk/işleme girdileri hâlâ engeldir; kapsam dışında kalan eşleşmeler, hiç eşleşme bulunmamasından ayrı bildirilir.

**Toplu işlemler** > **Çeviri belleğini yeniden kullan**, tam olarak aynı kaynak metne, metin kurallarına, kategoriye, bağlama ve diyalog komşularına sahip diğer kayıtlara bir kaydın onaylanmış çevirisini sunar. Sadece filtrelenmiş sayfaları değil, tüm projeyi kapsar. İsteğe bağlı olarak, mevcut model ayarları ve sözlük/stil ile yapılan uyarı içermeyen onaylanmamış model çevirilerini de yeniden kullanır ve zaten onaylanmamış bir çevirisi olan kayıtlara yalnızca geçmişe eklenen adaylar ekler. Önizleme; siz onaylamadan önce yeni adayları, çakışmaları (birbirinden farklı kaynak çeviriler; bunlar için hiçbir şey yeniden kullanılmaz) ve atlanan kayıtları sayar. Adaylar asla onaylanmaz ve hiçbir zaman bir onayın, taslağın veya mevcut çevirinin yerine geçmez; inceleme ve geçmiş, onları kaynak kayıtlarıyla birlikte **Çeviri belleği** olarak etiketler. Aynı kaynak metin farklı bir çeviri gerektirebilir, bu nedenle her birini inceleyin.

**Toplu işlemler** > **Yerel inceleyiciyi çalıştır** isteğe bağlıdır ve yalnızca siz onayladığınızda çalışır. Önce yerel sunucunuzu başlatın ve modeli kendiniz yükleyin; uygulama asla bir model başlatmaz veya indirmez ve sunucuya ulaşılamazsa bir mesajla durur. Filtrelerle eşleşen ve aynı ayarlarla henüz incelenmemiş her güncel çeviriyi 500'lük parçalar halinde **Model** kısmında seçilen modele gönderir; bu model yalnızca sorun kodları (anlam, eksiklik, ekleme, terminoloji, ton, dil bilgisi) ve kısa bir not ekleyebilir. İnceleme ve geçmiş bunları, onları oluşturan model ile birlikte **Yerel inceleyici** olarak gösterir. Metni, durumları, kontrolleri veya onayları asla değiştirmezler ve incelenen metinle birlikte kalırlar: bir düzenlemeden sonra artık uygulanmazlar. **Yerel incelemeyi duraklat** etkin isteklerin bitmesini bekler; **Yerel incelemeyi sürdür** aynı kayıtlara aynı modelle devam eder. **Yerel incelemeyi iptal et**, projeyi veya uygulamayı kapatmak ya da sunucunun durması tamamlanmış incelemeleri korur; inceleyiciyi aynı filtre ve ayarlarla tekrar çalıştırmak kaldığı yerden devam eder. İnceleme çalışırken çeviri işleri ve diğer model istekleri bekler; bunları çalıştırmak için incelemeyi duraklatın. Model önerileri yanlış olabilir; kararı incelemeniz verir.

İnceleme filtreleri ayrıca dosya yolu öneki, kayıt anahtarı öneki (örneğin `dialogue/start`), tam konuşmacı (anlatım için `narrator`), çeviri kaynağı ve yerel inceleyici sonucu ile listeyi daraltabilir. **Toplu işlemler** > **Filtrelenen çevirileri onayla** bu filtrelerle eşleşen her kaydın mevcut çevirilerini tüm sayfalarda onaylar. İlk diyalogda dahil etmediğiniz sürece “İnceleme gerekli” olarak işaretli kayıtlar ve yerel inceleyici kodu olan kayıtlar dışarıda kalır; taslaklar, kuyruğa alınmış kayıtlar, biçim veya denetim işareti sorunları ve mevcut onaylar her zaman dışarıda kalır. Önizleme filtreleri, sayıları, hariç tutulma nedenlerini ve örnekleri gösterir; bunları kontrol ettiğinizi işaretleyin, ardından gösterilen ifadeyi yazın. Onaylamadan önce seçim değişirse hiçbir şey onaylanmaz; önizlemeyi yeniden açın. Proje, bu tür her onayın hangi çevirileri kapsadığını kaydeder. Toplu geri alma yoktur, bu nedenle önce filtreleri ve örnekleri kontrol edin.
