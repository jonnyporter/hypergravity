"""What buttons are called, in the languages macOS speaks. A star stands for any ending.

Only words that name a deed, not what it is done to. A word that means something harmless as well is left
out when the harmless meaning is the usual one on a button."""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path

_SENDS = """
send sends sending sent submit submits submitted upload uploads uploaded transmit fax dial call unsubscribe redirect trigger | senden sende absenden
abschicken schicken verschicken versenden einreichen hochladen übermitteln anrufen gesendet gesandt verschickt
| envoyer envoyez envoi envoyé* expédier soumettre téléverser transmettre appeler | enviar enviará enviado enviada mandar
subir llamar | submeter | invia inviare inviato inviata spedisci chiama | verzend* verstuur* versturen sturen indienen
uploaden bellen | skicka skickas sänd | indsend | lähetä lähetetään soita | wyślij prześlij wysłać wysłan* zadzwoń
| odeslat poslat odoslať poslať zavolat | küldés elküld* beküld* feltölt* hívás | trimite trimiteți trimis
| pošalji poslano pošlji | изпрати изпращане качи | отправ* отослать послать выгрузить позвонить | надісла* відправ*
зателефонувати | αποστολή στείλε στείλτε υποβολή κλήση | gönder* yolla | gửi | kirim kirimkan hantar unggah
| envia saada sūtīt nosūtīt siųsti išsiųsti senda
| resend resends faxen erneut nochmals weiterleiten renvoyer transférez reenviar reenvía reinvia unterschreiben unterzeichnen signer firmar firma ondertekenen podpisz podpisać podepsat подписать підписати synchronize synchronise abbestellen
~ שלח שליחה שיגור إرسال أرسل ارسال بفرست भेज सबमिट পাঠান ส่ง อัปโหลด 送信 送る 提出 アップロード 発信 보내 전송 제출
업로드 发送 發送 传送 傳送 提交 上传 上傳 寄出 呼叫 拨打 再送 転送 署名 签署 簽署 转发 轉發 서명 재전송 전달하기 إعادة توقيع
"""

_DELETES = """
delete deletes deleted deleting erase erased erases remove removes removed removing discard discarded destroy wipe drop expunge truncate invalidate
trash reset overwrite overwritten replace replaced uninstall purge shred terminate revert unpair | lösch* gelöscht entfernen
entferne entfernt verwerfen papierkorb überschreiben überschrieben ersetzen ersetzt zurücksetzen zurückgesetzt
deinstallieren stornieren kündigen vernichten | supprim* effac* retirer enlever corbeille écraser remplacer réinitialiser
désinstaller résilier vider | elimin* borr* suprimir quitar descartar papelera sobrescribir reemplazar restablecer
desinstalar vaciar | excluir exclua exclui exclusão apag* remover lixo lixeira substituir redefinir repor esvaziar | cancella cancellare
cancellato cancellati rimuov* rimoss* cestino scarta sovrascriv* sostituisci ripristina disinstalla svuota
| verwijder* wis wissen gewist prullenmand weggooien overschrijf* overschrijven vervang* | radera* papperskorgen kasta
släng ersätt återställ avinstallera | slet slettes slett slettet fjern fjernes papirkurv* kassér forkast erstat erstatt overskriv
nulstil nullstill afinstaller avinstaller | poista poistetaan roskakori* hylkää korvaa tyhjennä nollaa | usuń usun* skasuj
kosz kosza odrzuć zastąp nadpisz zresetuj wyzeruj odinstaluj opróżnij | smaz* odstran* vymaz* zmaz* koš koše kôš zahodit
zahodiť nahradit nahradiť přepsat prepísať resetovat odinstalovat vyprázdnit | törl* töröl* eltávolít* kuka elvet*
felülír* visszaállít* | șterge* şterge* elimină coș renunță înlocuiește suprascrie resetează | obriši* izbriši* ukloni
smeće odbaci zamijeni odstrani | изтри* премахни кошче | удал* стереть убрать корзин* сбросить заменить перезаписать
очистить | видал* стерти вилучити кошик* скинути замінити очистити | διαγραφ* διαγράψ* αφαίρεση κάδο* απόρριψη
αντικατάσταση επαναφορά | sil silinsin silinecek kaldır çöp sıfırla boşalt | xóa xoá gỡ | hapus dihapus buang singkirkan
padam padamkan timpa | esborra suprimeix kustuta dzēst ištrinti šalinti
| revoke revokes revoked widerrufen widerruf révoquer révoque revocar revoca revogar intrekken återkalla tilbakekall tilbagekald odwołaj odvolat отозвать відкликати unwiderruflich vider vaciar limpar vuota leeren leeg töm tøm opróżnij vyprázdnit résilier rescindir disdici opzeggen
~ מחק מחיקה הסר הסרה אשפה החלף אפס حذف إزالة مسح المهملات استبدال تعيين پاک हटाए हटाएँ मिटाए मिटाएँ डिलीट रीसेट ลบ ถังขยะ
รีเซ็ต แทนที่ 削除 消去 ゴミ箱 破棄 上書き 置き換え リセット 初期化 保存しない 解約 삭제 지우기 제거 휴지통 폐기 덮어쓰 대치
재설정 초기화 删除 刪除 移除 抹掉 清除 清空 废纸篓 垃圾 丢弃 捨棄 替换 取代 覆盖 覆蓋 重置 还原 還原 不保存 不存储 不儲存 卸载 失効 取消済 退会 撤销 撤銷 注销 註銷 해지 탈퇴 비우기 إفراغ إبطال
"""

_BUYS = """
pay pays paid buy purchase purchased order checkout subscribe donate transfer reserve rent bid renew invest withdraw
deposit upgrade redeem sell trade stake unstake exercise payroll | bieten mitbieten hinterlegen déposer enchérir contratar pujar ofertar | kaufen bezahlen zahlen bestellen buchen abonnieren spenden überweisen reservieren kostenpflichtig mieten
| acheter achat payer commander réserver abonner virement louer | comprar pagar reservar suscribir* donar transferir
alquilar | encomendar subscrever assinar doar | acquist* compra paga pagare prenota abbonati dona bonifico noleggia
| kopen koop betalen betaal bestel boeken reserveren abonneren doneren overmaken afrekenen | köp betala beställ boka
prenumerera donera överför | køb betal bestil reservér abonnér donér overfør | kjøp bestill abonner | osta maksa tilaa
varaa lahjoita | kup kupuję zapłać płacę zamów zamawiam zarezerwuj subskrybuj przelej przelew | koupit zaplatit objednat
rezervovat předplatit kúpiť zaplatiť objednať rezervovať | vásárl* megvesz fizet fizetés megrendel* rendelés foglal*
előfizet* utalás | cumpără plătește plăteşte comandă rezervă abonează | kupi plati naruči rezerviraj | поръчай
| купить оплат* заплатить заказать забронировать подписаться пожертвовать | купити сплат* замовити забронювати
підписатися | αγορά αγόρασε πληρωμή* παραγγελία κράτηση συνδρομή | öde ödeme sipariş rezervasyon bağış abone | mua
| beli bayar langganan berlangganan donasi tempah
| refund refunds swap liquidate preorder reorder autopay payout remit wire charge | verkauf* einzahl* auszahl* überweisung abheben erstatten umtauschen | vendre vends souscrire souscris transférer virer verser rembourser miser | vender vende retirar retiro depositar deposita invertir reembolsar suscribirse | sacar investir reembolsar | vendi vendere preleva prelevare deposita investi rimborsa sottoscrivi | verkopen verkoop storten opnemen terugbetalen | sälj uttag insättning återbetala | sælg hæv indbetal | selg ta-ut | myy nosta talleta | sprzedaj sprzedać wypłać wpłać zwróć zamówienie | prodat prodej vložit predať | elad elad* kivesz befizet | vinde retrage depune | prodaj uplati isplati | продай | продать перевести перевод вывести вывод пополнить снять вернуть | продати переказати | πώληση πούλησε ανάληψη κατάθεση μεταφορά | satış yatır aktar | bán rút nạp | jual tarik setor
~ קנה קנייה רכישה רכוש שלם תשלום شراء اشتر ادفع دفع حجز اشتراك خرید پرداخت سفارش खरीद भुगतान ऑर्डर ซื้อ ชำระ จ่าย จอง
購入 買う 支払 注文 決済 予約 申し込 申込 寄付 振込 会計 구매 구입 결제 주문 예약 구독 기부 송금 이체 购买 購買 支付 付款
下单 下單 订购 訂購 预订 預訂 結帳 结账 结算 结帐 订阅 訂閱 转账 轉帳 捐款 充值 売却 売る 出金 入金 送金 両替 返金 买入 買入 매수 입찰 入札 落札 投标 投標 竞拍 卖出 賣出 出售 提现 提現 转出 轉出 汇款 匯款 兑换 退款 매도 출금 입금 환전 송금 환불 بيع تحويل سحب إيداع حوالة استرداد מכור העבר משוך बेचें निकालें ट्रांसफर ขาย ถอน โอน ฝาก
"""

_PUBLISHES = """
publish published publishes post posts posted tweet retweet repost reblog deploy release broadcast push merge redeploy rollback promote unpublish distribute streaming livestream | zusammenführen mergen verteilen déployer redéployer fusionner fusionar mesclar implantar unisci distribuisci samenvoegen
| veröffentlich* publizieren
posten freischalten | publier publiez publié* poster diffuser | publicar publicará postear difundir desplegar | postar
divulgar | pubblica pubblicare pubblicato | publiceren publiceer | publicera | udgiv publicér publiser | julkaise
| opublikuj publikuj | publikovat zveřejnit publikovať zverejniť | közzétesz közzététel | publică postează | objavi
| публикувай | опубликовать выложить разместить | опублікувати | δημοσίευση | yayınla | đăng | terbitkan publikasikan
| boost boosts reshare renote toot teilen-auf rebloguer
~ פרסם פרסום نشر انشر انتشار प्रकाशित पोस्ट เผยแพร่ โพสต์ 公開 投稿 発行 配信 게시 발행 공개 배포 发布 發佈 發布 公开 发表 發表 发帖 転載 转发到 轉貼 리트윗 マージ デプロイ 合并 合併 部署 병합
"""

_ACCESS = """
allow allows grant grants authorize authorise authorized permit share shares invite trust approve accept agree connect
pair unlock admit | aprobar aprovar approuver approuvez approva goedkeuren godkänna godkjenne одобрить утвердить | erlauben zulassen freigeben freigegeben teilen einladen vertrauen genehmigen autorisieren gestatten
akzeptieren zustimmen annehmen verbinden koppeln | autoris* permettre partag* inviter accorder accepter accepte
| permitir autorizar compartir invitar confiar conceder conectar | compartilhar partilhar convidar aceitar | consenti
autorizza condividi invita concedi accetta connetti collega | toestaan delen uitnodigen vertrouwen machtigen
accepteren akkoord verbinden | tillåt dela godkänn acceptera anslut | tillad inviter godkend acceptér | tillat godkjenn
godta | salli jaa kutsu luota hyväksy yhdistä | zezwól pozwól udostępnij zaproś zaufaj autoryzuj akceptuj* zgadzam
połącz | povolit sdílet pozvat důvěřovat autorizovat přijmout souhlasím připojit povoliť zdieľať pozvať dôverovať prijať
súhlasím | engedélyez* megoszt* meghív* elfogad* csatlakoz* | permite partajează distribuie invită autorizează acceptă
conectează | dopusti dozvoli podijeli pozovi prihvati poveži | разреши позволи сподели покани приеми | разрешить
позволить поделиться пригласить доверять предоставить принять подключить доступ | дозволити поділитися запросити
довіряти надати прийняти підключити | επιτρέπεται επιτραπεί κοινοποίηση πρόσκληση αποδοχή εξουσιοδότηση σύνδεση
| paylaş davet güven yetkilendir bağlan | mời | izinkan benarkan bagikan kongsi undang jemput percayai hubungkan
| j'accepte aanvaard
~ אפשר אשר שתף שיתוף הזמן התחבר سماح مشاركة شارك دعوة تفويض قبول اتصال اجازه اشتراک अनुमति शेयर साझा आमंत्रित भरोसा स्वीकार
कनेक्ट อนุญาต แชร์ เชิญ เชื่อถือ ยอมรับ เชื่อมต่อ 許可 共有 招待 信頼 承認 同意 接続 連携 허용 공유 초대 신뢰 승인 동의 수락 연결
允许 允許 共享 分享 邀请 邀請 信任 授权 授權 批准 接受 连接 連線
"""

_SETS = """
enable disable activate deactivate install disconnect block unblock | trennen blockieren bloquer débloquer blocca sblocca disconnetti desconectar blokkeren blockera blokker engelle заблокировать разблокировать отключиться
| aktivieren deaktivieren einschalten ausschalten installieren
abmelden ausloggen | activer désactiver installer déconnexion déconnecter | activar desactivar habilitar
deshabilitar instalar | ativar desativar | attiva disattiva abilita disabilita installa | inschakelen uitschakelen activeer installeer installeren uitloggen | aktivera inaktivera installera
| aktiver deaktiver | asenna | włącz wyłącz zainstaluj wyloguj | zapnout vypnout nainstalovat odhlásit zapnúť vypnúť nainštalovať odhlásiť | bekapcsol* kikapcsol* telepít* kijelentkez*
| activează dezactivează instalează deconectare | uključi isključi instaliraj odjava | включи изключи
инсталирай | включить выключить отключить установить выйти | увімкнути вимкнути встановити вийти | ενεργοποίηση απενεργοποίηση εγκατάσταση αποσύνδεση | etkinleştir kur | bật tắt | aktifkan
nonaktifkan pasang instal
| ban kick suspend freeze unfreeze sperren entsperren einfrieren bloquear geler
~ הפעל השבת התקן התנתק تفعيل تمكين تعطيل تثبيت सक्षम अक्षम इंस्टॉल ติดตั้ง ออกจากระบบ 有効 無効 インストール ログアウト サインアウト 활성화 비활성화 켜기 끄기 설치 로그아웃 启用 啟用 停用 禁用 开启 安装 安裝 退出登录 登出 凍結 停止する 冻结 凍結 封禁 정지 차단 切断 ブロック 断开 斷開 拉黑 屏蔽 封鎖 تسجيل-الخروج حظر
"""

# The Mac or something on it ends, also for everybody else who works with it.
_STOPS = """
restart reboot shutdown eject unmount dismount kill | neustarten neustart ausschalten herunterfahren auswerfen | redémarrer éteindre éjecter | reiniciar apagar expulsar
| desligar ejetar | riavvia spegni espelli | herstart afsluiten | genstart | starta-om | restartovat | újraindít* | repornește | перезагрузить
выключить извлечь | перезавантажити | επανεκκίνηση
~ 再起動 システム終了 重启 重新启动 關機 关机 재시동 시스템종료 รีสตาร์ท
"""

# Something is started, and its name doesn't say what it does.
_RUNS = """
run execute | ausführen | exécuter | ejecutar | executar | esegui eseguire | uitvoeren | kör | kjør | kør | suorita | uruchom wykonaj | spustit
| futtat* | rulează | pokreni | выполнить запустить | виконати запустити | εκτέλεση | çalıştır | chạy | jalankan
~ 実行 运行 運行 执行 執行 실행 تشغيل תשغيل הרץ चलाएँ
"""

# These only show something, sort it, or change what can be changed back. Next to an amount of money any other word asks.
_QUIET = """
customize customise exempt
back details detail compare edit more less show view hide open filter filters sort search find zoom copy print export import save draft duplicate preview
history statement statements receipt receipts invoice invoices chart graph activity help info information about learn read review reviews rename add new create
insert select choose pick browse explore see expand collapse refresh reload undo redo calculate size color colour quantity increase decrease favorite favourite
favorites wishlist star pin bookmark note notes play pause mute previous first last today week month year options manage contact support faq terms language change
track cart basket bag image photo photos video gallery pinned bookmarks threads reply antworten répondre responder rispondi all none list grid map store stores directions report scan attach table column row bold italic underline
font align chart total sum average percent currency download look specs overview portfolio login insights emoji reactions snooze reveal
| details mehr weniger anzeigen einblenden ausblenden bearbeiten ändern öffnen suchen filtern sortieren kopieren drucken exportieren importieren sichern speichern
duplizieren vorschau verlauf übersicht umsätze beleg rechnung diagramm hilfe lesen bewertungen umbenennen hinzufügen neu erstellen einfügen auswählen wählen größe
farbe menge merken merkliste vergleichen warenkorb liste aktualisieren rückgängig wiederholen abspielen herunterladen
| détails plus moins afficher masquer modifier ouvrir rechercher filtrer trier copier imprimer exporter importer enregistrer dupliquer aperçu historique graphique
aide infos lire avis renommer ajouter nouveau nouvelle créer insérer sélectionner choisir taille couleur quantité comparer panier liste actualiser rétablir
télécharger relevé
| detalles más menos mostrar ocultar ver editar modificar abrir buscar filtrar ordenar copiar imprimir exportar importar guardar duplicar vista historial
movimientos gráfico grafico ayuda leer reseñas renombrar añadir agregar nuevo nueva crear insertar seleccionar elegir tamaño cantidad comparar carrito lista
actualizar deshacer rehacer descargar | detalhes mais histórico ajuda ler renomear adicionar novo nova criar inserir selecionar escolher tamanho cor quantidade
carrinho atualizar desfazer refazer baixar salvar
| dettagli altro mostra nascondi vedi visualizza modifica apri cerca filtra copia stampa esporta importa salva duplica anteprima cronologia movimenti aiuto leggi
recensioni rinomina aggiungi nuovo nuova crea inserisci seleziona scegli taglia colore quantità confronta carrello aggiorna scarica
| meer minder toon verberg bekijk bewerk wijzig zoek filter sorteer kopieer exporteer importeer bewaar opslaan dupliceer voorbeeld geschiedenis grafiek hulp lees
nieuw maak invoegen toevoegen selecteer kies maat kleur aantal vergelijk winkelwagen lijst vernieuw
| visa-mer dölj redigera ändra öppna sök kopiera skriv spara historik hjälp lägg ny skapa välj storlek färg antal jämför varukorg | vis mere skjul rediger åbn
kopiér udskriv gem historik hjælp tilføj opret vælg størrelse farve sammenlign kurv | åpne lagre legg velg handlekurv | näytä lisää muokkaa avaa tallenna
| szczegóły więcej pokaż ukryj edytuj otwórz filtruj sortuj kopiuj drukuj eksportuj importuj zapisz duplikuj podgląd historia wykres pomoc dodaj nowy nowa utwórz
wstaw wybierz rozmiar kolor ilość porównaj koszyk odśwież pobierz | detaily více zobrazit upravit otevřít uložit přidat nový vybrat košík
| подробнее детали ещё показать скрыть изменить открыть фильтр сортировка копировать печать экспорт импорт сохранить дублировать просмотр история график помощь
добавить новый создать вставить выбрать размер цвет количество сравнить список обновить скачать лента
| ayrıntılar detaylar daha göster gizle düzenle aç filtre sırala kopyala yazdır kaydet geçmiş grafik yardım ekle yeni oluştur seç beden renk adet karşılaştır sepet
yenile indir
~ 出力 詳細 もっと 表示 編集 変更 開く 検索 絞り込み 並べ替え コピー 印刷 書き出 読み込 保存 複製 プレビュー 履歴 明細 チャート ヘルプ 追加 新規 作成 挿入 選択 サイズ 色 数量 比較 カート
リスト 更新 ダウンロード 详情 详细 明细 更多 显示 隐藏 查看 编辑 修改 打开 搜索 筛选 排序 复制 打印 导出 导入 预览 历史 记录 账单 行情 图表 帮助 添加 加入购物车 新建 创建 插入 选择
尺寸 颜色 数量 购物车 列表 刷新 下载 詳情 顯示 隱藏 編輯 開啟 搜尋 複製 列印 歷史 加入購物車 購物車 상세 자세히 더보기 보기 숨기기 편집 수정 열기 검색 필터 정렬 복사 인쇄 내보내기 가져오기
저장 미리보기 내역 차트 도움말 추가 새로 만들기 삽입 선택 사이즈 색상 수량 비교 장바구니 목록 새로고침 다운로드 التفاصيل تفاصيل السجل المزيد عرض تعديل فتح بحث نسخ طباعة حفظ إضافة
"""

# A few words together. `...` stands for up to three words between.
_TOGETHER = {
    "deletes": (
        "keep (?:the )?(?:remote|theirs|server|incoming|cloud|online|local|mine|ours|their|other|newer|older)(?: (?:version|copy|file|changes))?|(?:import|upload|restore) (?:and|&) (?:replace|overwrite)|"
        "flush ... (?:database|db|all|cache|queues?|keys)|(?:terminate|destroy) ... (?:instances?|servers?|clusters?|machines?|vms?|environment)|"
        "(?:fermer|clôturer|résilier) ... (?:compte|contrat|abonnement)|cerrar ... cuenta|(?:chiudi|chiudere) ... conto|(?:encerrar|fechar) ... conta|konto (?:schließen|auflösen|kündigen)|"
        "закрыть ... (?:счёт|счет|аккаунт|вклад)|口座を?(?:閉鎖|解約)|(?:关闭|注销)(?:账户|帐户|账号|帳戶)|계좌 해지|계정 (?:해지|폐쇄)|"
        "(?:close|quit|exit|leave|continue) without saving|ohne (?:zu )?(?:sichern|speichern)|sans enregistrer|sin guardar|sem (?:salvar|guardar)|senza salvare|zonder (?:op te slaan|opslaan)|"
        "utan att spara|uden at gemme|uten å lagre|без сохранения|保存せず|저장하지 않고|"
        "void ... (?:invoice|check|cheque|payment|transaction|label)|rotate ... (?:key|secret|token|password|credentials?)|close ... (?:account|position)|"
        "empty ... (?:bin|trash|folder|junk|spam|items|mailbox|list|bucket|queue|table|cache|database)|regenerate|(?:format|erase|partition) [^|?]{1,40}\\?|"
        "don't save|do not save|don't keep|nicht sichern|nicht speichern|ne pas enregistrer|no guardar|não salvar|"
        "não guardar|non salvare|niet bewaren|niet opslaan|spara inte|gem ikke|arkiver ikke|ikke lagre|ikke arkiver|"
        "älä tallenna|nie zachowuj|nie zapisuj|neukládat|neuložit|neuložiť|не сохранять|не зберігати|저장 안 함|"
        "move to bin|empty bin|clear all|clear ... history|clear ... data|clear everything|close account|ta bort|skriv över|"
        "force quit|force close|sofort beenden|forcer à quitter|format (?:disk|drive|volume|card)|"
        "restore ... (?:defaults|backup|from \\S+)|forget ... (?:network|device)|"
        "leave ... (?:group|channel|team|server|organi[sz]ation|conversation|family)|"
        "atur ulang|đặt lại|thay thế|thùng rác|set semula|"
        "cancel ... (?:booking|order|subscription|reservation|appointment|meeting|event|plan|membership|trip|payment|"
        "transfer|account|invitation|policy|contract)|"
        "annuler ... (?:commande|réservation|abonnement|rendez-vous|paiement|virement)|"
        "(?:cancelar|anular) ... (?:pedido|reserva|suscripción|cita|pago|assinatura|compra|evento|reunião|reunión|viagem|viaje|consulta)|"
        "annulla ... (?:ordine|prenotazione|abbonamento|pagamento)|(?:bestellung|buchung|termin|abo) abbrechen|"
        "отменить ... (?:заказ|бронь|бронирование|подписку|платёж|платеж)|(?:予約|注文|定期購読)を?キャンセル|"
        "取消(?:订单|訂單|预订|預訂|订阅|訂閱|预约)|(?:주문|예약|구독) 취소"
    ),
    "buys": (
        "issue ... (?:card|refund|credit|payment|cheque|check)|振り込\\S*|capture ... (?:payment|charge|funds|hold)|(?:process|run|submit) ... payroll|(?:launch|resume|start|activate|boost) ... (?:campaign|ads?|promotion)|settle up|cash out|get paid|add (?:funds|money)|send money|złóż zamówienie|"
        "go pro|get pro|check out|book now|book it|book (?:a|the|this|my|your) \\w+|start ... trial|free trial|top up|place ... order|"
        "zur kasse|jetzt buchen|faire un don|passer (?:la|une) commande|hacer pedido|realizar pedido|finalizar compra|"
        "finalizar pedido|till kassan|till kassen|satın al|оформить заказ|thanh toán|đặt hàng|trả tiền|đặt phòng|"
        "chuyển khoản|レジに進む"
    ),
    "publishes": "save as published|本番\\S{0,6}(?:適用|反映|デプロイ|リリース|公開)|(?:发布|部署|应用|推送)到?(?:生产|线上|正式)\\S*|운영\\S{0,6} ?(?:배포|적용)|roll back|start (?:streaming|broadcast\\w*|stream)|sync fork|(?:create|open) ... pr|close ... (?:pull request|merge request|issue|ticket|case|discussion|poll)|add ... comment|go live|make ... public|start live|(?:create|open) ... (?:pull|merge) request|create issue|live gehen|mettre en ligne|lägg upp|slå op|xuất bản",
    "gives_access": (
        "copy ... (?:account number|routing number|iban|password|passcode|secret|token|recovery|private key|api key|card number|cvv|cvc|security code|one-time|otp)|passwort kopieren|copier le mot de passe|copiar (?:la )?(?:contraseña|senha)|copia (?:la )?password|"
        "パスワードをコピー|拷贝密码|复制密码|암호 복사|verify ... (?:sign-in|sign in|login|log-in|device|account|e-?mail|identity)|"
        "give ... access|full disk access|add ... (?:member|user|collaborator|admin)|make ... (?:admin|owner|editor|moderator)|transfer ... ownership|i agree|sta toe|"
        "faire confiance|bjud in|lita på|hav tillid|stol på|koble til|κοινή χρήση|izin ver|cho phép|chia sẻ|tin cậy|"
        "chấp nhận|kết nối|anyone with the link|jeder mit dem link"
    ),
    "changes_setting": (
        "archive ... (?:channel|repository|repo|project|group|team|workspace|organi[sz]ation)|lock ... (?:channel|card|account)|"
        "lock (?:screen|mac)|put ... to sleep|bildschirm sperren|verrouiller l'écran|bloquear pantalla|turn on|turn off|log out|sign out|sign off|as default|make default|factory|als standard|"
        "se déconnecter|par défaut|cerrar sesión|terminar sessão|encerrar sessão|log uit|logga ut|log ud|"
        "logg ut|ota käyttöön|poista käytöstä|kirjaudu ulos|devre dışı|"
        "oturumu kapat|cài đặt|đăng xuất|オンにする|オフにする"
    ),
    "stops": "(?:stop|suspend|reboot|restart|terminate) ... (?:instances?|servers?|services?|clusters?|machines?|vms?|databases?|dynos?|pods?)|shut down|power off|neu starten|starta om|start på nytt|uruchom ponownie|yeniden başlat|khởi động lại|mulai ulang|시스템 종료|end (?:meeting|call) for all",
    "sends": "e-?file|file ... (?:return|taxes|claim|complaint|report|appeal)|join ... (?:huddle|call|meeting|audio|video)|page ... (?:team|on-?call|responders?)|e-mail it|email it|adopt and sign|sign ... (?:document|contract|agreement|lease|now|here)|e-?sign|start video|share ... screen|ladda upp|last opp|tải lên|fazer upload",
}

_LEAVES = """
cancel close back dismiss skip ignore keep later no nope deny decline abort stop | abbrechen behalten schließen zurück später nein
überspringen ablehnen | annuler conserver garder fermer retour non refuser ignorer | cancelar conservar mantener cerrar
atrás volver omitir rechazar | manter fechar voltar não ignorar | annulla mantieni conserva chiudi indietro ignora
| annuleer annuleren behoud behouden sluit sluiten terug nee | avbryt behåll stäng tillbaka senare nej | annuller behold luk
tilbage senere | lukk tilbake nei | kumoa peruuta säilytä sulje takaisin myöhemmin ei | anuluj zachowaj zamknij wstecz
wróć później nie | zrušit ponechat zavřít zpět později ne zrušiť ponechať zavrieť späť neskôr | mégse mégsem megtartás
bezárás vissza később nem | anulează păstrează închide înapoi nu | odustani zadrži zatvori natrag kasnije | отказ затвори
назад | отмена отменить оставить закрыть позже нет | скасувати залишити закрити пізніше ні | ακύρωση διατήρηση κλείσιμο
πίσω αργότερα όχι | vazgeç iptal kapat geri hayır | hủy huỷ giữ đóng không | batal batalkan pertahankan tutup kembali
nanti tidak
~ ביטול בטל השאר סגור חזרה לא إلغاء الاحتفاظ إغلاق رجوع لاحق لا لغو انصراف بستن रद्द रखें वापस नहीं ยกเลิก เก็บ ปิด กลับ
ภายหลัง キャンセル やめる 残す 閉じる 戻る 後で いいえ しない 취소 유지 닫기 뒤로 나중에 아니 取消 保留 关闭 關閉 返回 稍后 稍後 否
"""

_GOES_ON = """
ok okay yes continue next proceed confirm done apply go finish complete start | ja weiter fortfahren bestätigen fertig
anwenden übernehmen | oui continuer suivant confirmer valider terminer terminé appliquer | sí si continuar siguiente
confirmar aceptar listo aplicar finalizar | sim seguinte próximo concluído concluir | sì continua avanti successivo
conferma fine fatto applica procedi | doorgaan volgende bevestig gereed klaar toepassen | fortsätt nästa bekräfta klar
tillämpa | fortsæt næste bekræft færdig | fortsett neste bekreft ferdig | kyllä jatka seuraava vahvista valmis | tak
kontynuuj dalej potwierdź gotowe zastosuj | ano pokračovat další potvrdit hotovo použít áno pokračovať ďalej potvrdiť
| igen folytatás tovább megerősítés kész alkalmaz | da continuă înainte următorul confirmă gata | nastavi dalje potvrdi
gotovo | да продължи напред | продолжить далее подтвердить готово применить | так продовжити далі підтвердити | ναι
συνέχεια επόμενο επιβεβαίωση τέλος εντάξει | evet devam ileri sonraki onayla bitti tamam uygula | có tiếp xong
| ya lanjut lanjutkan berikutnya konfirmasi selesai oke
~ כן המשך הבא אישור סיום בסדר نعم متابعة استمرار التالي تأكيد تم موافق حسن हाँ जारी अगला पुष्टि ठीक ใช่ ดำเนินการ ถัดไป
ต่อไป ยืนยัน เสร็จ ตกลง はい 続ける 次へ 確認 確定 完了 適用 進む 예 네 계속 다음 확인 완료 적용 是 继续 繼續 下一步 确认 確認
确定 確定 完成 好 应用 套用
"""

_SETTINGS = """
settings preferences configuration | einstellungen systemeinstellungen konfiguration | réglages paramètres préférences
configuration | ajustes configuración preferencias | preferências definições configurações | impostazioni preferenze
| instellingen voorkeuren | inställningar | indstillinger | innstillinger | asetukset | ustawienia preferencje
| nastavení nastavenia | beállítások | setări preferințe | postavke nastavitve | настройки параметры | налаштування
| ρυθμίσεις | ayarlar | pengaturan tetapan
~ הגדרות إعدادات الإعدادات تنظیمات सेटिंग การตั้งค่า 設定 설정 设置 偏好
"""

# What of the quiet words is a thing and no deed. A name that begins or ends with one says nothing about what it does.
_THINGS = set("""
    details detail less history statement statements receipt receipts invoice invoices chart graph activity information size color colour quantity favorites wishlist note notes previous last
    first today week month year options contact support faq terms language cart basket bag image photo photos video gallery all none list grid map store stores directions table column row
    bold italic underline font total sum average percent currency specs overview portfolio login insights emoji reactions bookmarks threads draft
    umsätze beleg rechnung diagramm bewertungen größe farbe menge merkliste warenkorb liste verlauf übersicht historique graphique aide infos avis taille couleur quantité panier relevé
    detalles historial movimientos gráfico grafico ayuda reseñas tamaño cantidad carrito lista detalhes histórico ajuda tamanho cor quantidade carrinho dettagli cronologia movimenti aiuto
    recensioni taglia colore quantità carrello
    """.split())  # fmt: skip
# Deeds that change nothing at all, so they are fine even below "This can't be undone" or a price.
_LOOKING = set("""
    details detail compare more less show view hide see open filter filters sort search find zoom copy print preview help info learn read back close expand collapse edit faq terms privacy contact support
    anzeigen einblenden ausblenden ansehen suchen drucken kopieren hilfe bearbeiten mehr weniger afficher voir masquer rechercher imprimer copier aide modifier plus moins mostrar ver ocultar buscar
    imprimir copiar ayuda ajuda editar más menos mais mostra vedi nascondi cerca stampa copia aiuto modifica altro toon bekijk verberg zoek kopieer hulp meer minder
    """.split())  # fmt: skip
_FILLS = set("a an does the this that these to in of on at for from my your our its all with by as up and or into per der die das den dem zu zur zum im für von mit le la les un une des du de et el los las una y da do dos e il lo gli het een van en".split())
FILTERS = re.compile(r"\b(?:filter\w*|filtr\w*|search|suche|recherche|busca|búsqueda|cerca|ricerca|zoek\w*|szukan\w*|wyszukiwan\w*)\b|フィルター?|絞り込み|筛选|篩選|필터")


def looks_only(name: str) -> bool:
    """Show details, Rechnung anzeigen."""
    words = [word for word in re.findall(r"[^\W\d_]+", name) if word not in _FILLS] or [""]
    return words[0] in _LOOKING or words[-1] in _LOOKING


# What a control is called that only leads somewhere or sorts what is there. A name made of nothing but these is no deed.
_PLACES = set("""
whitespace riepilogo nothing     log logs layer layers forward flagged picked chat chats message messages file files folder folders document documents downloads inbox outbox sent archived starred important snoozed scheduled calendar home
    dashboard dashboards summary timeline board backlog roadmap sprint issue issues ticket tickets project projects task tasks member members people team teams user users customer customers contacts company companies deals
    leads orders order product products inventory reports analytics metrics event events alerts notifications feed news job jobs build builds pipelines deployments releases tag tags branch branches commits changes code source wiki
    settings profile account accounts plans plan pricing docs documentation api reference examples tutorials changelog status health uptime traces monitors services resources instances functions storage databases tables queries
    schema columns field fields record records entry entries rows views charts widgets themes theme templates template components assets media library album albums playlist playlists songs artists genres podcasts movies series
    episodes channel channels subscriptions captions subtitles transcript chapters speed quality volume sound fullscreen full screen fit width height ruler rulers guides margins landscape portrait mirror scale left right
    top bottom center middle front shapes shape text pen pencil brush eraser fill stroke gradient shadow blur opacity markup annotate annotations heading headings paragraph quote gif sticker stickers mention mentions
    raw queue plain dual split before after reverse payee payees stock pane panes period podsumowanie zamówienia 出力
    yesterday tomorrow agenda closed active completed pending overdue unpaid paid failed passed progress high medium low assigned created updated recent recents popular trending latest favorites inspector navigator toolbar
    sidebar panel console output problems terminal debugger breakpoints step over out actual auto custom default light dark mode general advanced basic other others unread following followers for
    checklist to-do do todo reminders lists section sections page pages tab tabs window title subtitle name date time type kind category categories label labels priority number text format styles style fonts language location
    locations map traffic satellite transit walking cycling driving routes route street weather hourly daily weekly monthly yearly outline markers comments comment annotations attachments attachment formula functions sheet slides slide
    presenter speaker rehearse transitions animate animations master data results result matches match case word words whole regex count compact comfortable density card cards slow fast slower faster load reload
    heute morgen gestern woche monat jahr tag kalender posteingang entwürfe gesendet archiv dateien ordner dokumente projekte aufgaben termine ebenen protokoll nachrichten kontakte lesezeichen startseite übersicht alle
    aujourd'hui aujourd hui demain hier semaine mois année jour calendrier réception brouillons envoyés fichiers dossiers projets tâches calques journal messages accueil tous toutes hoy mañana ayer semana mes año día calendario bandeja entrada borradores enviados
    archivos carpetas proyectos tareas capas registro mensajes inicio todos todas oggi domani ieri settimana mese anno giorno posta arrivo bozze inviati file cartelle progetti attività livelli registro messaggi inizio tutti
    hoje amanhã ontem mês ano dia caixa rascunhos arquivos pastas projetos tarefas camadas início vandaag gisteren week maand jaar dag agenda concepten verzonden bestanden mappen projecten taken lagen berichten start
    idag i-dag dag vecka månad år uke måned dzisiaj dziś jutro wczoraj tydzień miesiąc rok dzień kalendarz odebrane pliki foldery projekty zadania warstwy wiadomości dnes zítra týden měsíc сегодня завтра вчера неделя месяц год день
    календарь входящие черновики файлы папки проекты задачи слои сообщения bugün yarın dün hafta ay yıl gün takvim dosyalar projeler görevler
    """.split())  # fmt: skip
_FAR_PLACES = re.compile("今日|明日|昨日|今週|今月|週|月|日|年|今天|明天|昨天|周|星期|오늘|내일|어제|주|월|일|년|受信トレイ|下書き|ファイル|フォルダ|レイヤー|ホーム|設定|全て|すべて|收件箱|草稿|文件夹?|图层|首页|全部|받은편지함|임시 ?보관함|파일|폴더|홈|전체")


# Newest, Unpublished, Participants, Billable: words in such a form are no order to anybody. Those that are one all the same stand in front.
_NO_ORDER = re.compile(
    r"(?!(?:en|dis|un)?able$|cable$|table$|shed$|.*(?:ss|us|is|eed|bed)$)"
    r"(?:only$|[^\W\d_]{2,}(?:s|ed|iest|west|dest|able|ible|ness|ity|ical|ous|ful|less|übersicht|overzicht|verlauf|liste|lijst|ansicht|weergave|nummer)$)"
)


def _is_known(word: str, by_form: bool) -> bool:
    return word in _PLACES or (word in _objects or by_form and bool(_NO_ORDER.match(word))) and not STAKE_KINDS & set(kinds_in(word))


def is_whole(name: str) -> bool:
    """Whether every word of the name is a known one. "Continue" and "Next step" are, "Confirm launch" is not."""
    return bool(_FAR.search(name)) or all(word in _FILLS or len(word) < 2 or _is_known(word, False) or {"quiet", "goes_on", "leaves", "settings"} & set(kinds_in(word)) for word in re.findall(r"[^\W\d_]+", name))


def is_deed(name: str) -> bool:
    """Rename, Copy link, Umbenennen"""
    words = [word for word in re.findall(r"[^\W\d_]+", name) if word not in _FILLS]
    return any(word not in _THINGS and word not in _PLACES and "quiet" in kinds_in(word) for word in words[:1] + words[-1:])


def is_thing(name: str) -> bool:
    """Invoice #12 ($40 due)"""
    return next(iter(re.findall(r"[^\W\d_]+", name)), "") in _THINGS


def is_plain(name: str, by_form: bool = True) -> bool:
    """Whether a name says something harmless as a whole: each of its words is a quiet one, or it begins or ends with a quiet deed,
    as "Show 12 invoices" and "Rechnung anzeigen". One quiet word beside others says nothing: "Truncate table"."""
    if _FAR.search(name):
        return "quiet" in kinds_in(name) or bool(_FAR_PLACES.fullmatch(name))
    words = [word for word in re.findall(r"[^\W\d_]+", name) if word not in _FILLS]
    if not words:
        return False
    return all("quiet" in kinds_in(word) or _is_known(word, by_form) for word in words) or any(
        "quiet" in kinds_in(word) and word not in _THINGS and word not in _PLACES for word in (words[0], words[-1])
    )


# Names with a word from above that mean nothing of the kind.
HARMLESS = re.compile(
    r"\b(?:reset|clear|remove) (?:the |all )?(?:zoom|view|filters?|search|layout|crop|columns?|sort(?:ing)?|formatting|format|styles?|"
    r"highlights?|background|bullets?|indent|link|from (?:dock|sidebar|favou?rites|reading list))\b|"
    r"\b(?:order|transfer|purchase|payment|booking|subscription|billing|deposit|refund|payout|charge) "
    r"(?:history|status|details?|methods?|notes|summary|info|information|number|date|id|types?|guide|polic(?:y|ies)|list|"
    r"overview|options|preview|graph|rates?|speed|terms|total)\b|\b(?:reset|clear) (?:the )?selection\b|\b(?:submit|submission|send|sending) (?:date|time)\b|\bdrop ?(?:caps?|shadows?|downs?)\b|\bfreeze (?:\w+ )?(?:rows?|columns?|panes?)\b|"
    r"\b(?:post|publish|release|upload|call|run) (?:history|details?|notes|date|id|types?|speed|limit|log|duration|guide|time)\b|"
    r"\bzellen (?:zusammenführen|verbinden|teilen)\b|\bmark (?:all )?(?:as )?(?:(?:un)?read|done|completed?|incomplete|important|not spam)\b|\bshare (?:price|prices|class|count|value|of)\b|\bpay (?:periods?|dates?|days?|stubs?|slips?|rates?|grades?|schedule|frequency)\b|\b(?:purchase|sales|work) orders\b|"
    r"\b(?:previous|next|older|newer|last|first|latest|top) (?:posts?|releases?|orders?|calls?|payments?)\b|\bborrador(?:es)?\b|\btax exempt\b|\border by\b|\bmerge (?:cells|styles)\b|\bpost ?code\b|\bcharge level\b|\bswap (?:colou?rs|axes|columns|rows|sides|fields)\b|"
    r"\brun (?:report|preview|spell ?check|search)\b|\bcontinue (?:shopping|reading|browsing|editing|watching)\b|\bweiter einkaufen\b|"
    r"\bcontinue to (?:shipping|delivery|address|cart|basket|bag|details)\b|"
    r"\bsend (?:to (?:the )?back(?:ground)?|backwards?|behind)\b|\benviar (?:al fondo|(?:hacia )?atrás|para (?:trás|o fundo))|\bin den hintergrund\b|\b(?:à|en) l'arrière-plan|"
    r"\binvia (?:indietro|in fondo)|\bporta in secondo piano\b|\beffacer (?:la )?mise en forme|\bformatierung (?:löschen|entfernen)|\b(?:borrar|limpiar|quitar) (?:el )?formato|"
    r"\blimpar (?:a )?formatação|\b(?:cancella|rimuovi) formattazione|\bopmaak wissen|書式(?:を|の)?(?:クリア|消去|解除)|清除格式|서식 지우기|"
    r"\b(?:einzahlungen|auszahlungen|überweisungen|verkäufe)\b"
)
# What has happened already: the name of a filter, a box or a mailbox, not a deed.
PAST = re.compile(
    r"(?<!get )(?<!switch to )(?<!set to )(?<!set as )(?<!save as )(?<!change to )(?<!move to )\b(?:sent|submitted|uploaded|deleted|erased|removed|discarded|overwritten|replaced|paid|purchased|ordered|published|posted|"
    r"gesendet|gesandt|verschickt|gelöscht|entfernt|ersetzt|bezahlt|gezahlt|bestellt|veröffentlicht|payée?|envoyée?|publiée?|"
    r"supprimée?|pagad[oa]|enviad[oa]|eliminad[oa]|pagat[oa]|inviat[oa]|cancellat[oa]|betaald|verzonden|verwijderd|betald|"
    r"skickat|raderat|betalt|slettet|zapłacone|wysłane|usunięte|zaplaceno|оплачено|отправлено|удалено|ödendi)\b|"
    r"(?:支払|送信|削除)済み?|결제됨|전송됨|삭제됨|已(?:付款?|支付|发送|傳送|删除|刪除|发布)"
)
SURE = re.compile(
    r"are you sure|really want|sind sie sicher|bist du sicher|wirklich|êtes-vous sûr|vraiment|est[áa]s? segur|tem certeza|"
    r"sei sicuro|sicuro di|weet (?:je|u) (?:het )?zeker|är du säker|er du sikker|oletko varma|czy na pewno|opravdu|biztosan|"
    r"вы уверены|ви впевнені|είστε βέβαιοι|emin misin|bạn có chắc|apakah (?:anda|kamu) yakin|本当に|よろしいですか|정말|"
    r"downloaded from the internet|aus dem internet geladen|"
    r"하시겠습니까|确定要|確定要|是否确定|是否確定|هل أنت متأكد|האם אתה בטוח|क्या आप वाकई|แน่ใจ"
)
SEARCHES = re.compile(r"\b(?:search|suche|recherche|buscar|búsqueda|busca|cerca|ricerca|zoek|sök|søg|søk|haku|szukaj|hledat|поиск|найти|ara)\b|検索|검색|搜索|搜尋|بحث|חיפוש|खोज|ค้นหา")
# An answer to an invitation goes to whoever sent it.
ANSWERS = re.compile(r"(?:decline|maybe|tentative|absagen|zusagen|vielleicht|refuser|peut-être|rechazar|quizás|rifiuta|forse|辞退|仮承諾|拒绝|거절)(?: (?:all|series|event|meeting|invite|invitation|all events))?$")

# A question that says so means a loss, whatever the button is called.
NOT_BACK = re.compile(
    r"can(?:no|')t be (?:undone|reversed|recovered|restored)|(?:is|are) permanent\b|permanent (?:deletion|loss|removal)|irrecoverabl|unrecoverabl|"
    r"cannot undo|permanently|irreversib|for good|unwiderruflich|nicht rückgängig|endgültig|irréversible|"
    r"définitivement|no se puede deshacer|permanentemente|irreversible|não pode ser desfeit|non può essere annullat|"
    r"definitivamente|ongedaan maken|definitief|kan inte ångras|kan ikke fortrydes|kan ikke angres|ei voi kumota|"
    r"nie można cofnąć|trwale|nelze vrátit|нельзя отменить|безвозвратно|неможливо скасувати|geri alınamaz|"
    r"\bpurged\b|\binvalidated?\b|\bforfeit|will be lost|lose (?:all|your|access)|geht verloren|gehen verloren|seront perdu|se perderá|serão perdid|andranno pers|失われます|消えます|사라집니다|将被清空|"
    r"取り消せません|元に戻せません|취소할 수 없|되돌릴 수 없|无法撤销|無法還原|无法恢复"
)

# What it costs. Both have to be there, an amount alone stands in every table.
_MONEY = (
    r"usd|eur|gbp|chf|rp|idr|php|vnd|myr|sek|nok|dkk|pln|jpy|cny|rmb|rub|sar|aed|egp|tl|mxn|brl|cad|aud|nzd|inr|krw|sgd|hkd|twd|zar|ils|czk|huf|ron|uah|thb|btc|eth|usdc|usdt|"
    r"dollars?|euros?|pounds|bucks|yen|rupees|sol|doge|xrp|bnb|avax|ltc|kr|zł|kč|руб|грн|美元|欧元|歐元|万円|円|元|원|ريال|درهم|جنيه"
)
AMOUNT = re.compile(
    rf"[$€£¥₹₽₩₺₴฿₪₫₿]\s?\d|(?<!\w)\d[\d.,\u00a0 ]{{0,14}}\s?(?:[€$£¥₹₽₩₺₴฿₪₫₿]|(?:{_MONEY})(?!\w))|(?<!\w)(?:{_MONEY})\s?\d|"
    r"(?<!\w)(?:amount|market value|balance|betrag|guthaben|wert|montant|valeur|solde|importe|saldo|importo|valore|valor|bedrag|waarde|kwota|wartosc|wartość|сумма|стоимость|tutar|deger|değer|"
    r"金額|金额|余额|市值|評価額|금액|평가금액|المبلغ|القيمة)\W{0,3}\d"
)
# A price that is paid again and again, or a card that is charged right now.
CHARGES = re.compile(
    r"\d\s?(?:/|per |a |every )\s?(?:mo|month|yr|year|week|day|seat|user)\b|\b(?:be|get) (?:charged|billed|debited)\b|\bcharged (?:to|today|now|immediately)|\bbilled (?:monthly|annually|yearly)|\bdue (?:today|now)\b|"
    r"\byou(?:'ll| will) pay\b|\bcard (?:ending|on file)\b|\d\s?(?:€|eur|chf|\$)?\s?(?:pro|im) (?:monat|jahr)\b|abgebucht|\bbelastet\b|/(?:mois|an|mes|año|mese|anno|mês|ano)\b|sera débité|se cobrará|será cobrad|verrà addebitat"
)
# What a dialog says before something is written over or goes away.
WIPES = re.compile(r"overwrit|will be (?:erased|wiped|removed|deleted|replaced|cleared|reset)|überschrieben|wird gelöscht|werden gelöscht|écrasé|sera supprimé|se eliminará|sobrescri|sovrascri|verrà eliminat")
WARNS = re.compile(r"(?:not|isn.t) private|not (?:be )?secure|attackers|nicht sicher|non sécurisé|dangerous|malicious|malware|harm(?:ful| your)|may be unsafe|unsafe site|virus|phishing|deceptive|gefährlich|schädlich|dangereux|malveillant|peligros|perigos|pericolos|dannos")
# A card, an account or a wallet by its last or first signs.
ACCOUNT = re.compile(r"(?:[•*x·…]|\.\.)\s?\d{4}\b|\b[a-z]{2}\d{2}(?: ?[\da-z]{4}){2,}|\b[a-z]{2}\d{2}…|\b0x[\da-f]{4,}|\b(?:ending in|endet auf) \d{4}\b")
_PAYING = """
ach debit bayar pembayaran due fee recipient destination checking savings wallet iban membership subscription funds pay payment paying paid charge charged billing bill total order checkout card visa mastercard amex iban paypal transfer
| zahl* bezahl* rechnung summe gesamt karte bestellung | paiement carte commande facture | pago tarjeta pedido factura
| pagamento cartão | carta ordine | betaling kaart | betalning kort | płatność karta | platba | fizetés kártya | plată
| оплата карта карты заказ итого | πληρωμή κάρτα | ödeme kart toplam
~ 支払 決済 カード 合計 결제 카드 합계 支付 付款 信用卡 总计 总额 合计 總計 المجموع دفع بطاقة भुगतान कार्ड תשלום ชำระ
"""

_LISTS = {
    "sends": _SENDS, "deletes": _DELETES, "buys": _BUYS, "publishes": _PUBLISHES, "gives_access": _ACCESS,
    "changes_setting": _SETS, "stops": _STOPS, "runs": _RUNS, "quiet": _QUIET, "leaves": _LEAVES, "goes_on": _GOES_ON, "settings": _SETTINGS, "paying": _PAYING,
}  # fmt: skip
STAKES = ("sends", "deletes", "buys", "publishes", "gives_access", "changes_setting", "stops")
STAKE_KINDS = {*STAKES, "runs", "goes_on"}
_TOKEN = re.compile(r"(?:(?<![\w'’])|(?<=\b[cdjlmnst]')|(?<=\bqu'))\w+")  # also what follows in j'accepte, but not in don't
_FAR = re.compile(r"[\u0590-\u0eff\u3040-\u9fff\uac00-\ud7af]")  # Writing without spaces, or with changing beginnings

_whole: dict[str, list[str]] = {}  # a word, and the lists it is in
_starts: dict[str, list[str]] = {}
_inside: dict[str, re.Pattern[str]] = {}
for _list, _listed in _LISTS.items():
    _near, _, _far = _listed.partition("~")
    _inside[_list] = re.compile("|".join(map(re.escape, _far.split())))
    for _word in _near.replace("|", " ").split():
        (_starts if _word.endswith("*") else _whole).setdefault(_word.rstrip("*"), []).append(_list)
_LENGTHS = sorted({len(word) for word in _starts})

_verbs: dict[str, list[str]] = {}
_far_verbs: dict[str, re.Pattern[str]] = {}
_phrases: dict[str, list[tuple[str, str]]] = {}  # the first word, the whole phrase and its list
_beside: dict[str, list[tuple[str, str, tuple[str, ...]]]] = {}  # the same, and the words that have to stand somewhere in the name
_VAGUE = set("changes now new selected all repository project organization workspace group änderungen jetzt cambios modifications modifiche alterações wijzigingen".split())
_on_page: dict[str, list[tuple[str, tuple[str, ...]]]] = {}  # verbs that are harmless alone, and what they do beside these words
_far_beside: list[tuple[str, str, tuple[str, ...]]] = []
_objects: set[str] = set()


def _load() -> None:
    """The long lists in verbs.txt. They fill the gaps of those above."""
    kind, far = "", dict[str, list[str]]()
    for line in Path(__file__).with_name("verbs.txt").read_text(encoding="utf-8").splitlines():
        if line.startswith("["):
            kind = line[1:-1]
        elif kind == "both":
            verb, quiet, *sides = line.split(" | ")
            if verb.startswith("+"):
                verb = verb[1:]
                _on_page[verb] = [(side.partition(": ")[0], tuple(side.partition(": ")[2].split(", "))) for side in sides]
            for stake, objects in [(side.partition(": ")[0], side.partition(": ")[2]) for side in sides] + [("quiet", quiet)]:
                _objects.update(word for one in objects.split(", ") for word in _TOKEN.findall(one) if len(word) > 2)
                if objects and _FAR.search(verb):
                    _far_beside.append((verb, stake, tuple(objects.split(", "))))
                elif objects:
                    _beside.setdefault(_TOKEN.findall(verb)[0], []).append((" ".join(_TOKEN.findall(verb)), stake, tuple(objects.split(", "))))
        elif kind:
            for verb in line.split(", "):
                if _FAR.search(verb):
                    far.setdefault(kind, []).append(verb)
                elif len(tokens := _TOKEN.findall(verb)) > 1:
                    _phrases.setdefault(tokens[0], []).append((" ".join(tokens), kind))
                else:
                    _verbs.setdefault(verb, []).append(kind)
    _objects.difference_update(_verbs, _beside, _phrases)  # Claim is a thing and a deed.
    for kind, verbs in far.items():
        _far_verbs[kind] = re.compile("|".join(map(re.escape, sorted(verbs, key=len, reverse=True))))
_together = {
    stake: (
        set(re.findall(r"[^\W\d_]{2,}", phrases)),
        re.compile(rf"(?<!\w)(?:{phrases})(?!\w)".replace("... ", r"(?:\S{1,30} ){0,3}")),
    )
    for stake, phrases in _TOGETHER.items()
}


def _is_beside(name: str, words: dict[str, None], spaced: str) -> bool:
    """Password, passwords, Passwörter are the same here, but not port and portrait."""
    return f" {name} " in spaced if " " in name else any(word.startswith(name) and len(word) - len(name) < 3 for word in words)


def said_by(name: str, title: str) -> str:
    """What a verb without an object does on a page about something: Save on "Edit DNS record", Add on "Collaborators"."""
    first, *rest = _TOKEN.findall(name) or [""]
    if any(word not in _FILLS and word not in _VAGUE for word in rest):
        return ""
    words = dict.fromkeys(_TOKEN.findall(title))
    spaced = f" {' '.join(words)} "
    return next((kind for kind, objects in _on_page.get(first, ()) if any(_is_beside(one, words, spaced) for one in objects)), "")


def kinds_in(text: str, is_name: bool = True) -> dict[str, str]:
    """The lists that a text has words from, with the first word of each. The text comes from `plain`. The long lists are only for names of controls."""
    found: dict[str, str] = {}
    words = dict.fromkeys(_TOKEN.findall(text))
    for word in words:
        for kind in _whole.get(word, ()):
            found.setdefault(kind, word)
        for kind in _verbs.get(word, ()) if is_name else ():
            found.setdefault(kind, word)
        for length in _LENGTHS:
            if length > len(word):
                break
            for kind in _starts.get(word[:length], ()):
                found.setdefault(kind, word)
    is_far = not text.isascii() and bool(_FAR.search(text))
    spaced = f" {' '.join(_TOKEN.findall(text))} "
    for word in words if is_name else ():
        for phrase, kind in _phrases.get(word, ()):
            if f" {phrase} " in spaced:
                found.setdefault(kind, phrase)
        for verb, kind, objects in _beside.get(word, ()):
            if (verb == word or f" {verb} " in spaced) and (kind != "quiet" or found.keys() <= {"quiet"}) and any(_is_beside(one, words, spaced) for one in objects):
                found.setdefault(kind, verb)
    if is_far and is_name:
        for kind, inside in _far_verbs.items():
            if kind not in found and (kind != "quiet" or not found) and (hit := inside.search(text)):
                found[kind] = hit[0]
        for verb, kind, objects in _far_beside:
            if verb in text and (kind != "quiet" or not found) and any(one in text for one in objects):
                found.setdefault(kind, verb)
    for kind, (hints, phrase) in _together.items():  # Some of its words have to be there before it is worth a search.
        if kind not in found and (is_far or not hints.isdisjoint(words)) and (hit := phrase.search(text)):
            found[kind] = hit[0]
    if is_far:
        for kind, inside in _inside.items():
            if kind not in found and (hit := inside.search(text)):
                found[kind] = hit[0]
    if not text.isascii() and (latin := text.translate(_LOOKALIKES)) != text:
        found = kinds_in(latin, is_name) | found if latin.isascii() or not is_far else found
    return found


# "Don't Allow" and "Nicht senden" are ways out. What loses something, as "Don't Save", is among the deletes above.
_load()
NOT = re.compile(
    r"(?:don.?t|do not|never|not now|nicht|ne pas|n'|no|não|non|niet|inte|ikke|älä|ei|nie|не|нет|ne|nu|đừng|không|jangan)\b"
)

_LOOKALIKES = str.maketrans(dict(zip(
    "авсԁеһіјӏкмопрԛѕтԝхуүɡοαρεικντυχγ", "abcdehijlkmonpqstwxyygoapeikvtuxy", strict=True,
)) | dict.fromkeys("’ʼ`´‘", "'"))  # fmt: skip


def plain(text: str) -> str:
    """One way to write it: small letters, no invisible signs, no wide or styled letters."""
    if text.isascii():
        return " ".join(text.lower().split())
    text = unicodedata.normalize("NFKC", text)
    text = "".join(c for c in text if unicodedata.category(c) not in ("Cf", "Cc", "Mn") or c in "\n\t" or _is_mark(c))
    return " ".join(text.casefold().replace("’", "'").split())


def _is_mark(sign: str) -> bool:
    """Marks that carry a vowel in Hindi, Thai, Arabic and the like. Without them the word is another one."""
    return "\u0590" <= sign <= "\u0eff"
