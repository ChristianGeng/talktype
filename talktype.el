;;; talktype.el --- Receive TalkType dictation through emacsclient -*- lexical-binding: t; -*-

;; Copyright (C) 2026 Christian Geng

;; Author: Christian Geng
;; Maintainer: Christian Geng
;; Version: 0.1.0
;; URL: https://github.com/ChristianGeng/talktype
;; Package-Requires: ((emacs "27.1"))
;; Keywords: convenience, hardware
;; SPDX-License-Identifier: MIT

;; This file is not part of GNU Emacs.

;;; Commentary:

;; This is the Emacs half of TalkType (push-to-talk voice typing).  It
;; does nothing but show its lighter unless the TalkType program is
;; installed, which records and transcribes: see the README at
;; https://github.com/ChristianGeng/talktype.

;; TalkType streams dictated words into Emacs by calling these functions
;; through `emacsclient --eval', instead of sending keys: with evil in
;; normal state, in the minibuffer, isearch or org-agenda, keys are
;; commands.  The text arrives as a Lisp string argument, so it is only
;; ever inserted, never evaluated.
;;
;; A dictation is a region at point in the selected window's buffer:
;;
;;   (talktype-begin)                  open the region at point
;;   (talktype-append " some words")   insert at the region's end
;;   (talktype-set-tail " maybe words") show unsettled words at its end
;;   (talktype-replace-region "text")  replace the region's settled text
;;   (talktype-end)                    drop the tail, keep the text, close
;;
;; The tail is TalkType's guess at the words still being spoken, shown in
;; `talktype-tentative' and rewritten on every streaming pass; appended
;; text goes before it, and `talktype-end' removes it, so only settled
;; text stays and `talktype-undo-last' never sees the tail.
;;
;; While open, the region shows `talktype-provisional' and the mode line
;; shows `\='● REC\=' (face `talktype-recording'; `talktype-mode-line'
;; turns that off).  The region stays in the buffer it was opened in,
;; also when another buffer is selected meanwhile.  One dictation is one
;; undo step, unless the buffer was edited otherwise during it.  Point
;; follows the text only when it was at the region's end; the evil state
;; and the mark are not touched.
;;
;; `talktype-undo-last' deletes the last closed dictation again, as one
;; undo step, from any buffer — as long as its text is still exactly what
;; was dictated.  The four calls above are also commands, to try them by
;; hand with M-x, and so is `talktype-set-tail'.
;;
;; `talktype-switch-profile' switches TalkType to another profile: it
;; completes over the profiles that `talktype-profile' lists (the
;; active one marked, those in folders such as api/openai grouped by
;; folder), and runs `talktype-profile use NAME' in the
;; background, which restarts TalkType's service if it is running.
;;
;; `talktype-set-language' sets the dictation language on top of the
;; profile (`talktype-profile language CODE'), completing over the
;; codes the active engine takes; `talktype-toggle-language' switches
;; to the next language of `talktype-language-cycle' (English and
;; German by default), for a key binding.
;;
;; `talktype-usage' shows what dictation cost: `talktype-usage' (the
;; command) runs in the background and its summary, minutes and
;; estimated cost per provider by day and month and the providers'
;; balances, appears in the buffer *TalkType usage*.
;;
;; Setup: `(server-start)' and `(require 'talktype)', after installing
;; the package (MELPA) or putting this file's directory on `load-path'.

;; MIT License: see the LICENSE file in the repository.

;;; Code:

(require 'json)
(require 'seq)
(require 'subr-x)
(require 'cl-lib)
(require 'color)

(defgroup talktype nil
  "Dictation from TalkType through emacsclient."
  :group 'convenience
  :prefix "talktype-")

(defface talktype-provisional
  '((t :underline t))
  "Face of dictated text while the dictation is still open."
  :group 'talktype)

(defface talktype-tentative
  '((t :inherit shadow :slant italic))
  "Face of the tail: words of the open dictation that are not settled yet.
Where the theme lets the colour be computed, TalkType gives it a
foreground between the `default' face's foreground and background
\(`talktype-tail-blend'), since some themes make `shadow' nearly the
background.  It is recomputed on theme changes.  To use your own look,
customize this face (`M-x customize-face', `custom-set-faces' or
`set-face-attribute' on it, or define it in your theme): TalkType then
leaves it alone.  Without a computable colour (a text terminal) it
stays `shadow' in italics."
  :group 'talktype)

(defcustom talktype-tail-blend 0.5
  "Share of the default face's foreground in the tail's colour.
A number from 0 to 1: 0 is the background (invisible), 1 the foreground
of the text itself.  Used for `talktype-tentative' unless that face is
customized or themed."
  :type 'number
  :group 'talktype)

(defvar talktype--tail-applied nil
  "The spec `talktype--tail-update' last gave `talktype-tentative'.")

(defun talktype--tail-color (foreground background blend)
  "The colour BLEND of the way from BACKGROUND to FOREGROUND, as #RRGGBB.
BLEND is a number, clamped to 0..1.  Nil if a colour or BLEND is
unusable, such as \"unspecified-fg\" on a text terminal."
  (let ((fg (talktype--color-rgb foreground))
        (bg (talktype--color-rgb background)))
    (when (and fg bg (numberp blend))
      (let ((share (max 0.0 (min 1.0 (float blend)))))
        (apply #'format "#%02x%02x%02x"
               (cl-mapcar (lambda (f b)
                            (round (* 255 (+ b (* share (- f b))))))
                          fg bg))))))

(defun talktype--tail-customized-p ()
  "Non-nil if `talktype-tentative' is the user's or a theme's, not ours."
  (or (get 'talktype-tentative 'theme-face)
      (let ((override (get 'talktype-tentative 'face-override-spec)))
        (and override (not (equal override talktype--tail-applied))))
      ;; `set-face-attribute': a colour that is neither unset nor ours.
      (let ((colour (ignore-errors
                      (face-attribute 'talktype-tentative :foreground nil)))
            (ours (and talktype--tail-applied
                       (plist-get (cdar talktype--tail-applied)
                                  :foreground))))
        (and (stringp colour)
             (not (string-prefix-p "unspecified" colour))
             (not (equal colour ours))))))

(defun talktype--tail-update ()
  "Give `talktype-tentative' its colour from the current theme.
The blend of `talktype-tail-blend' between the `default' face's
foreground and background, in italics; without a computable colour,
`shadow' in italics.  A face the user or a theme customized is left
alone."
  (if (talktype--tail-customized-p)
      ;; A theme took the face over after we coloured it: stop overriding.
      (when (and talktype--tail-applied
                 (get 'talktype-tentative 'theme-face)
                 (equal (get 'talktype-tentative 'face-override-spec)
                        talktype--tail-applied))
        (face-spec-set 'talktype-tentative nil 'face-override-spec)
        (setq talktype--tail-applied nil))
    (let* ((colour (talktype--tail-color
                    (face-attribute 'default :foreground nil)
                    (face-attribute 'default :background nil)
                    talktype-tail-blend))
           (spec (if colour
                     `((t :foreground ,colour :slant italic))
                   '((t :inherit shadow :slant italic)))))
      (face-spec-set 'talktype-tentative spec 'face-override-spec)
      (setq talktype--tail-applied spec))))

(defun talktype--tail-theme-changed (&rest _theme)
  "Recompute the tail's colour after a theme change."
  (ignore-errors (talktype--tail-update)))

(defun talktype--tail-hooks (on)
  "Add (ON non-nil) or remove the theme hooks of `talktype--tail-update'."
  (dolist (hook '(enable-theme-functions disable-theme-functions))
    (when (boundp hook)
      (if on
          (add-hook hook #'talktype--tail-theme-changed)
        (remove-hook hook #'talktype--tail-theme-changed)))))

(defface talktype-recording
  '((t :foreground "red" :weight bold))
  "Face of the REC indicator while a dictation is open."
  :group 'talktype)

(defcustom talktype-mode-line t
  "Whether the mode line shows a REC indicator while a dictation is open."
  :type 'boolean
  :group 'talktype)

(defcustom talktype-profile-command "talktype-profile"
  "The command that lists and switches TalkType's profiles.
`talktype-switch-profile' runs it as `COMMAND --json' and
`COMMAND use NAME'."
  :type 'string
  :group 'talktype)

(defcustom talktype-language-cycle '("en" "de")
  "The languages `talktype-toggle-language' switches between, in order.
Language codes as `talktype-profile language' takes them; \"auto\"
lets the engine detect the language."
  :type '(repeat string)
  :group 'talktype)

(defcustom talktype-usage-command "talktype-usage"
  "The command that prints TalkType's usage summary.
`talktype-usage' runs it, with `--no-balance' given a prefix argument."
  :type 'string
  :group 'talktype)

(defconst talktype--mode-line-indicator
  (propertize " ● REC" 'face 'talktype-recording)
  "Element in `global-mode-string' while a dictation is open.")

(defvar talktype--overlay nil
  "Overlay spanning the open dictation, or nil when none is open.")

(defvar talktype--tail nil
  "Overlay spanning the open dictation's tail, or nil when it has none.
The tail sits at the end of `talktype--overlay'.  Front-advance: text
appended at its start stays outside it.")

(defvar talktype--change-group nil
  "Change group of the open dictation, amalgamated into one undo step.")

(defvar talktype--tick nil
  "`buffer-chars-modified-tick' after the dictation's last edit.
nil once someone else edited the buffer during the dictation.")

(defvar talktype--last nil
  "The last closed dictation: (BUFFER START-MARKER END-MARKER TEXT EDITED).
The end marker does not advance: text inserted at the end stays
outside the remembered region.  EDITED is non-nil when the region
stopped holding what TalkType wrote while it was open.")

(defvar talktype--written ""
  "Text TalkType wrote into the open dictation region.
Compared with the region's content: any difference means something
else -- the user, a change hook -- touched it.")

(defvar talktype--edited nil
  "Non-nil once the open dictation held something TalkType did not write.
Set when a write finds the region different from `talktype--written';
stays set when that write replaces the foreign text, so it is still
remembered that something else touched the dictation.")

(defun talktype--mode-line-show ()
  "Add the REC indicator to `global-mode-string', unless turned off.
The indicator goes on the default value, so a buffer-local
`global-mode-string' in whatever buffer is current cannot swallow it."
  (when talktype-mode-line
    (let ((global (default-value 'global-mode-string)))
      (unless (listp global)
        (setq global (list global)))
      (unless (member talktype--mode-line-indicator global)
        (set-default 'global-mode-string
                     (append global (list talktype--mode-line-indicator))))
      (talktype--global-guard))))

(defun talktype--mode-line-hide ()
  "Remove the REC indicator from `global-mode-string'."
  (let ((global (default-value 'global-mode-string)))
    (when (listp global)
      (set-default 'global-mode-string
                   (delete talktype--mode-line-indicator global)))))

(defun talktype--refuse (format-string &rest args)
  "Signal a `user-error' from FORMAT-STRING and ARGS, prefixed with TalkType.
The reason is also shown with `message' first: an error in a call
through `emacsclient --eval' goes back to emacsclient only, not to the
echo area."
  (let ((reason (apply #'format-message
                       (concat "TalkType: " format-string) args)))
    (message "%s" reason)
    (user-error "%s" reason)))

(defun talktype--check-writable (buffer)
  "Signal an error unless dictation may go into BUFFER."
  (unless (buffer-live-p buffer)
    (talktype--refuse "the dictation buffer is gone"))
  (with-current-buffer buffer
    (when (minibufferp)
      (talktype--refuse "not dictating into the minibuffer"))
    (when buffer-read-only
      (talktype--refuse "%s is read-only" (buffer-name)))
    (when (bound-and-true-p isearch-mode)
      (talktype--refuse "not dictating during isearch"))))

(defun talktype--region ()
  "The open dictation overlay, after checking its buffer can take text."
  (unless (overlayp talktype--overlay)
    (talktype--refuse "no dictation is open"))
  (talktype--check-writable (overlay-buffer talktype--overlay))
  talktype--overlay)

(defun talktype--put (overlay start end text)
  "Replace START to END in OVERLAY's buffer by TEXT and resize OVERLAY.
START to END lies within OVERLAY.  Point, in the buffer and in every
window showing it, moves to the end of TEXT only if it was at END."
  (let* ((buffer (overlay-buffer overlay))
         (windows (seq-filter (lambda (w) (= (window-point w) end))
                              (get-buffer-window-list buffer nil t))))
    (with-current-buffer buffer
      (unless (eql talktype--tick (buffer-chars-modified-tick))
        (setq talktype--tick nil))
      ;; A foreign edit since the last write shows as a region that no
      ;; longer holds `talktype--written'.  Remember it before the edit
      ;; below, which may overwrite and so erase the foreign text.
      (unless (equal (buffer-substring-no-properties
                      (overlay-start overlay) (overlay-end overlay))
                     talktype--written)
        (setq talktype--edited t))
      (let ((follow (= (point) end))
            (region-start (overlay-start overlay))
            (region-end (overlay-end overlay))
            ;; An edit sets `deactivate-mark'; evil's visual state and an
            ;; active region must survive dictation.
            (deactivate-mark nil))
        (save-excursion
          (goto-char start)
          (delete-region start end)
          (insert text))
        (move-overlay overlay region-start
                      (+ region-end (length text) (- start end)))
        ;; Keep track of what the region is meant to hold: a foreign
        ;; edit while it is open makes it differ.
        (setq talktype--written
              (concat (substring talktype--written 0
                                 (min (- start region-start)
                                      (length talktype--written)))
                      text
                      (substring talktype--written
                                 (min (- end region-start)
                                      (length talktype--written)))))
        (when follow
          (goto-char (+ start (length text))))
        (dolist (w windows)
          (set-window-point w (+ start (length text)))))
      (when talktype--tick
        (setq talktype--tick (buffer-chars-modified-tick))))))

(defun talktype--tail-start (overlay &optional tail)
  "Return the start of the tail of the dictation OVERLAY.
That is the end of its settled text.
TAIL defaults to `talktype--tail'; without one, OVERLAY's end."
  (let ((tail (or tail talktype--tail)))
    (if (and (overlayp tail) (overlay-buffer tail))
        (max (overlay-start overlay)
             (min (overlay-start tail) (overlay-end overlay)))
      (overlay-end overlay))))

(defun talktype--drop-tail ()
  "Remove the open dictation's tail from the buffer, if it has one.
The tail is TalkType's own and never settled, so it goes also from a
buffer that turned read-only meanwhile."
  (let ((tail talktype--tail)
        (overlay talktype--overlay))
    (setq talktype--tail nil)
    (when (overlayp tail)
      (unwind-protect
          (when (and (overlayp overlay)
                     (buffer-live-p (overlay-buffer overlay))
                     (eq (overlay-buffer tail) (overlay-buffer overlay)))
            (with-current-buffer (overlay-buffer overlay)
              (save-restriction
                (widen)
                (let ((inhibit-read-only t))
                  (talktype--put overlay (talktype--tail-start overlay tail)
                                 (overlay-end overlay) "")))))
        (delete-overlay tail)))))

;;;###autoload
(defun talktype-begin ()
  "Open a dictation region at point in the selected window's buffer.
A dictation still open is closed first."
  (interactive)
  (when talktype--overlay
    (talktype-end))
  (let* ((window (selected-window))
         (buffer (window-buffer window)))
    (talktype--check-writable buffer)
    (with-current-buffer buffer
      (let ((pos (window-point window)))
        ;; Front-advance: text typed at the start stays outside the region.
        (setq talktype--overlay (make-overlay pos pos buffer t nil))
        (overlay-put talktype--overlay 'face 'talktype-provisional)
        (overlay-put talktype--overlay 'talktype t)
        (setq talktype--written ""
              talktype--edited nil
              talktype--tail nil)
        (setq talktype--change-group (prepare-change-group buffer))
        (activate-change-group talktype--change-group)
        (setq talktype--tick (buffer-chars-modified-tick))))
    (talktype--mode-line-show))
  (ignore-errors (talktype--tail-update))
  (talktype--tail-hooks t)
  t)

;;;###autoload
(defun talktype-read-file (file)
  "Return the UTF-8 text in FILE as a string, and delete FILE.
TalkType passes dictated text this way: `emacsclient --eval' arguments
are visible to other users in /proc/PID/cmdline, a file only the user can
read is not.  The file is deleted even if reading it fails."
  (unwind-protect
      (with-temp-buffer
        (let ((coding-system-for-read 'utf-8-unix))
          (insert-file-contents file))
        (buffer-string))
    (ignore-errors (delete-file file))))

;;;###autoload
(defun talktype-append (text)
  "Insert TEXT at the end of the open dictation region, before its tail."
  (interactive (list (read-string "Text: ")))
  (let* ((overlay (talktype--region))
         (end (talktype--tail-start overlay)))
    (talktype--put overlay end end text))
  t)

;;;###autoload
(defun talktype-set-tail (text)
  "Show TEXT as the tail of the open dictation, replacing the old tail.
The tail holds words not settled yet, in face `talktype-tentative';
an empty TEXT removes it.  `talktype-end' drops whatever tail is left."
  (interactive (list (read-string "Tail: ")))
  (let* ((overlay (talktype--region))
         (start (talktype--tail-start overlay)))
    (talktype--put overlay start (overlay-end overlay) text)
    (cond
     ((equal text "")
      (when (overlayp talktype--tail)
        (delete-overlay talktype--tail))
      (setq talktype--tail nil))
     (t
      (unless (overlayp talktype--tail)
        (setq talktype--tail
              (make-overlay start start (overlay-buffer overlay) t nil))
        (overlay-put talktype--tail 'face 'talktype-tentative)
        ;; Above the dictation's own overlay, so the tail looks tentative.
        (overlay-put talktype--tail 'priority 1)
        (overlay-put talktype--tail 'talktype-tail t))
      (move-overlay talktype--tail start (+ start (length text))
                    (overlay-buffer overlay)))))
  t)

;;;###autoload
(defun talktype-replace-region (text)
  "Replace the settled text of the open dictation region by TEXT.
The tail, if any, stays after it."
  (interactive (list (read-string "Text: ")))
  (let ((overlay (talktype--region)))
    (talktype--put overlay (overlay-start overlay)
                   (talktype--tail-start overlay) text))
  t)

;;;###autoload
(defun talktype-end ()
  "Close the open dictation: drop its tail and face, keep its text.
Everything inserted since `talktype-begin' becomes one undo step, unless
the buffer was also edited otherwise meanwhile: one undo would then take
those edits along, so the dictation's steps stay separate."
  (interactive)
  ;; Before anything else, so the remembered text is the settled text and
  ;; the tail's removal is part of the dictation's undo step.  Closing
  ;; must not fail on it.
  (ignore-errors (talktype--drop-tail))
  (talktype--tail-hooks nil)
  (let* ((overlay talktype--overlay)
         (group talktype--change-group)
         (buffer (and group (caar group)))
         (alone (and talktype--tick (buffer-live-p buffer)
                     (eql talktype--tick
                          (buffer-chars-modified-tick buffer)))))
    (setq talktype--overlay nil
          talktype--change-group nil
          talktype--tick nil)
    (talktype--mode-line-hide)
    (unwind-protect
        (when (overlayp overlay)
          (let ((dictation-buffer (overlay-buffer overlay))
                (start (overlay-start overlay))
                (end (overlay-end overlay)))
            (when (and dictation-buffer start end)
              ;; Remember for `talktype-undo-last': the start marker
              ;; advances past text inserted at the start, the end
              ;; marker does not, so typing next to the dictation keeps
              ;; it exactly remembered.
              (with-current-buffer dictation-buffer
                (save-restriction
                  (widen)
                  (setq talktype--last
                        (list dictation-buffer
                              (copy-marker start t)
                              (copy-marker end)
                              (buffer-substring-no-properties start end)
                              (or talktype--edited
                                  (not (equal (buffer-substring-no-properties
                                               start end)
                                              talktype--written))))))))))
      (when (overlayp overlay)
        (delete-overlay overlay))
      (when (buffer-live-p buffer)
        (accept-change-group group)
        (when alone
          (undo-amalgamate-change-group group)))))
  t)

(defun talktype--shorten (text)
  "TEXT shortened to one line for the echo area."
  (truncate-string-to-width (subst-char-in-string ?\n ?\s text) 40 nil nil t))

;;;###autoload
(defun talktype-undo-last (&optional text)
  "Delete the last dictation, when its text is still as dictated.
With TEXT, as TalkType's undo key passes it, refuse unless that
dictation wrote exactly TEXT: another dictation ended since.
The dictation that the last `talktype-end' closed is removed from its
buffer as one undo step, from whatever buffer and window is current.
Refuses, changing nothing, while a dictation is open, when nothing is
remembered, or when the dictation was edited -- while it was open or
since it closed -- or its buffer was killed or is now read-only.
Point in the dictation's buffer lands where the text was when it was
inside or at the end of it."
  (interactive)
  (when (and (overlayp talktype--overlay)
             (buffer-live-p (overlay-buffer talktype--overlay)))
    (talktype--refuse "dictation in progress"))
  (unless talktype--last
    (talktype--refuse "no dictation to undo"))
  (when (and text (not (equal text (nth 3 talktype--last))))
    (talktype--refuse "the last dictation is another one"))
  (let ((buffer (nth 0 talktype--last))
        (start (nth 1 talktype--last))
        (end (nth 2 talktype--last))
        (text (nth 3 talktype--last)))
    (unless (buffer-live-p buffer)
      (talktype--refuse "the dictation's buffer is gone"))
    (with-current-buffer buffer
      (when buffer-read-only
        (talktype--refuse "%s is read-only" (buffer-name)))
      (when (nth 4 talktype--last)
        (talktype--refuse "the dictation was edited"))
      (save-restriction
        (widen)
        (unless (equal (buffer-substring-no-properties start end) text)
          (talktype--refuse "the dictation was edited"))
        (let ((group (prepare-change-group buffer))
              ;; An edit sets `deactivate-mark'; an active region or
              ;; evil's visual state must survive removing the dictation.
              (deactivate-mark nil))
          (unwind-protect
              (condition-case nil
                  (progn
                    (activate-change-group group)
                    (delete-region start end))
                (error
                 (talktype--refuse "the dictation cannot be removed")))
            (accept-change-group group)
            (undo-amalgamate-change-group group))))
      (set-marker start nil)
      (set-marker end nil)
      (setq talktype--last nil)
      (message "TalkType: removed last dictation \"%s\""
               (talktype--shorten text))))
  t)

;;; Profiles

(defun talktype--profile-json (&rest args)
  "What `talktype-profile-command' ARGS prints as JSON, as an alist.
Synchronous: it only reads files."
  (let ((errors (make-temp-file "talktype-profile-"))
        (shown (string-join args " ")))
    (unwind-protect
        (with-temp-buffer
          (let ((status
                 (condition-case err
                     (apply #'call-process talktype-profile-command nil
                            (list t errors) nil args)
                   (file-error
                    (user-error "TalkType: can't run %s: %s"
                                talktype-profile-command
                                (error-message-string err))))))
            (unless (eq status 0)
              (user-error "TalkType: %s %s failed (%s)%s"
                          talktype-profile-command shown status
                          (talktype--file-text errors ": "))))
          (goto-char (point-min))
          (let ((json-object-type 'alist)
                (json-array-type 'list)
                (json-key-type 'symbol)
                (json-null nil)
                (json-false nil))
            (condition-case nil
                (json-read)
              (error (user-error "TalkType: %s %s printed no JSON"
                                 talktype-profile-command shown)))))
      (delete-file errors))))

(defun talktype--profiles ()
  "TalkType's profiles, as `talktype-profile --json' lists them.
An alist: `active' (a name or nil), `state', `profiles' (names, those
in folders as `api/openai'), `groups' (names by folder) and
`language'.  Synchronous: listing only reads a directory."
  (talktype--profile-json "--json"))

(defun talktype--file-text (file prefix)
  "FILE's text, trimmed, after PREFIX; the empty string if it has none."
  (let ((text (with-temp-buffer
                (insert-file-contents file)
                (string-trim (buffer-string)))))
    (if (string-empty-p text) "" (concat prefix text))))

(defun talktype--profile-group (name transform)
  "The completion group of the profile NAME: its folder, \"profiles\" if none.
Profiles in folders below profiles/ are named with their folder
\(\"api/openai\"); with TRANSFORM non-nil the candidate stays the
whole name, which is what `talktype-profile use' takes.  Used as
the `:group-function' completion property (Emacs 30 and later)."
  (cond (transform name)
        ((string-match "\\`\\(.*\\)/[^/]*\\'" name) (match-string 1 name))
        (t "profiles")))

(defun talktype--read-profile ()
  "Read a profile name, or \"none\", with the active one marked."
  (let* ((data (talktype--profiles))
         (_ (when (equal (alist-get 'state data) "file")
              (user-error "TalkType: profile.yaml is a file, not a link; \
move it away to switch profiles")))
         ;; A dangling link loads no profile: none is what is active.
         (missing (equal (alist-get 'state data) "missing"))
         (active (or (and (not missing) (alist-get 'active data)) "none"))
         (choices (append (alist-get 'profiles data) '("none")))
         (completion-extra-properties
          (list :annotation-function
                (lambda (name) (when (equal name active) "  (active)"))
                :group-function #'talktype--profile-group)))
    (completing-read (format "TalkType profile (active: %s): "
                             (if missing
                                 (format "none, %s is missing"
                                         (alist-get 'active data))
                               active))
                     choices nil t nil nil
                     (and (member active choices) active))))

(defun talktype--profile-sentinel (process _event)
  "Report the result of the profile switch PROCESS once it has ended."
  (unless (process-live-p process)
    (let ((buffer (process-buffer process))
          (output ""))
      (when (buffer-live-p buffer)
        (setq output (string-trim (with-current-buffer buffer
                                    (buffer-string))))
        (kill-buffer buffer))
      (message "TalkType: %s"
               (cond ((not (string-empty-p output)) output)
                     ((eq (process-status process) 'exit)
                      (format "%s exited with %d" talktype-profile-command
                              (process-exit-status process)))
                     (t (format "%s %s" talktype-profile-command
                                (process-status process))))))
    ;; The switch changed the profile or the language: show it.
    (talktype--status-refresh)))

;;;###autoload
(defun talktype-switch-profile (name)
  "Switch TalkType to the profile NAME; \"none\" for none.
Runs `talktype-profile-command' in the background: restarting
TalkType's service takes a moment, and Emacs does not wait for it.
The result is shown in the echo area."
  (interactive (list (talktype--read-profile)))
  (when (or (null name) (string-empty-p name))
    (user-error "TalkType: no profile given"))
  (let ((buffer (generate-new-buffer " *talktype-profile*")))
    (condition-case err
        (make-process :name "talktype-profile"
                      :buffer buffer
                      :command (list talktype-profile-command "use" name)
                      :connection-type 'pipe
                      :noquery t
                      :sentinel #'talktype--profile-sentinel)
      (error
       (kill-buffer buffer)
       (user-error "TalkType: can't run %s: %s"
                   talktype-profile-command (error-message-string err)))))
  (message "TalkType: switching to profile %s..." name))

;;; Language (#139)

(defun talktype--language ()
  "The dictation language, as `talktype-profile language --json' gives it.
An alist: `language' (a code, nil for auto-detect), `override' (what
`talktype-set-language' stored, nil if nothing), `choices' (the codes
to offer), `only' (non-nil if the engine takes only those), `engines'
and `notes'."
  (talktype--profile-json "language" "--json"))

(defun talktype--read-language ()
  "Read a language for the active engine: a code, \"auto\" or \"none\"."
  (let* ((data (talktype--language))
         (current (or (alist-get 'language data) "auto"))
         (override (alist-get 'override data))
         (choices (append '("auto")
                          (remove "auto" (alist-get 'choices data))
                          '("none")))
         (completion-extra-properties
          (list :annotation-function
                (lambda (code)
                  (cond ((equal code current) "  (active)")
                        ((equal code "auto") "  (the engine detects it)")
                        ((equal code "none")
                         "  (the profile's or config's language)"))))))
    (talktype--check-language
     (completing-read (format "TalkType language (active: %s%s): "
                              current
                              (if override ", set here" ""))
                      choices nil nil nil nil current)
     choices
     (alist-get 'only data))))

(defun talktype--check-language (code choices only)
  "Return CODE if the engine takes it, else signal a `user-error'.
When ONLY is non-nil CHOICES is the complete list of codes; a regional
code such as \"pt-PT\" is taken when its language part (before `-' or
`_') is in CHOICES, as `talktype-profile language' checks it.  Without
ONLY any text is returned and the command validates it."
  (let ((base (downcase (car (split-string (or code "") "[-_]" t)))))
    (if (or (not only)
            (string-empty-p (or code ""))
            (member code choices)
            (member base choices))
        code
      (user-error "The active engine does not take the language %s" code))))

;;;###autoload
(defun talktype-set-language (code)
  "Set TalkType's dictation language to CODE, on top of the profile.
CODE is a language code such as \"de\", \"auto\" to let the engine
detect the language, or \"none\" for the profile's or config's
language again.  Interactively, completes over the codes the active
engine takes.  Runs `talktype-profile-command' in the background,
which restarts TalkType's service if it is running."
  (interactive (list (talktype--read-language)))
  (when (or (null code) (string-empty-p code))
    (user-error "TalkType: no language given"))
  (let ((buffer (generate-new-buffer " *talktype-language*")))
    (condition-case err
        (make-process :name "talktype-language"
                      :buffer buffer
                      :command (list talktype-profile-command "language" code)
                      :connection-type 'pipe
                      :noquery t
                      :sentinel #'talktype--profile-sentinel)
      (error
       (kill-buffer buffer)
       (user-error "TalkType: can't run %s: %s"
                   talktype-profile-command (error-message-string err)))))
  (message "TalkType: setting the language to %s..." code))

(defun talktype--language-key (code)
  "CODE as compared: lower case, `_' as `-' (\"EN_gb\" is \"en-gb\")."
  (subst-char-in-string ?_ ?- (downcase code)))

(defun talktype--next-language (current)
  "The language after CURRENT in `talktype-language-cycle'.
The first one if CURRENT (a code, or nil for auto-detect) is not in it.
Codes are compared as `talktype-profile' stores them, so \"EN\" in the
cycle matches the stored \"en\"."
  (let* ((key (talktype--language-key (or current "auto")))
         (rest (cdr (seq-drop-while
                     (lambda (code) (not (equal (talktype--language-key code) key)))
                     talktype-language-cycle))))
    (or (car rest) (car talktype-language-cycle))))

;;;###autoload
(defun talktype-toggle-language ()
  "Switch TalkType to the next language of `talktype-language-cycle'.
With the default (\"en\" \"de\"), English and German alternate.  Bind
it to a key to switch with one press."
  (interactive)
  (unless talktype-language-cycle
    (user-error "TalkType: `talktype-language-cycle' is empty"))
  (talktype-set-language
   (talktype--next-language (alist-get 'language (talktype--language)))))

;;; Usage

(defconst talktype--usage-buffer "*TalkType usage*"
  "The buffer `talktype-usage' shows the summary in.")

;; Buffer-local state of the usage buffer, kept across refreshes.
(defvar-local talktype--usage-no-balance nil
  "Whether the summary in this buffer was made with `--no-balance'.")
(defvar-local talktype--usage-by-profile nil
  "Whether the summary in this buffer was made with `--by-profile'.")
(defvar-local talktype--usage-refreshing nil
  "The process `g' started for this buffer and waits for, else nil.
It is t when the process is not known.")
(defvar-local talktype--usage-applied 0
  "The serial of the newest request whose output this buffer shows.")
(defvar talktype--usage-serial 0
  "Counts the requests `talktype--usage-start' made.")

(defcustom talktype-usage-timeout 120
  "Seconds after which a running `talktype-usage-command' is killed.
A hung command would otherwise keep `g' from refreshing for good.
nil: never."
  :type '(choice (natnum :tag "Seconds") (const :tag "Never" nil))
  :group 'talktype)

(defconst talktype--usage-header
  '(:eval (if talktype--usage-refreshing
              "TalkType usage: refreshing..."
            "TalkType usage: g refreshes (gr in evil), P per profile/provider, q closes"))
  "The header line of `talktype--usage-buffer'.")

(define-derived-mode talktype-usage-mode special-mode "TalkType-usage"
  "Major mode of the buffer `talktype-usage' shows its summary in.
\\{talktype-usage-mode-map}"
  :group 'talktype)

(define-key talktype-usage-mode-map "g" #'revert-buffer)
(define-key talktype-usage-mode-map "q" #'quit-window)
(define-key talktype-usage-mode-map "P" #'talktype-usage-toggle-by-profile)

(declare-function evil-set-initial-state "evil-core")
(declare-function evil-define-key* "evil-core")

(defun talktype--usage-evil-setup ()
  "Make the usage buffer refresh under evil, which takes `g' for itself.
The mode starts in motion state, where `gr' (evil-collection's key
for refreshing) reverts the buffer and `q' closes it."
  (evil-set-initial-state 'talktype-usage-mode 'motion)
  (evil-define-key* 'motion talktype-usage-mode-map
                    "gr" #'revert-buffer
                    "P" #'talktype-usage-toggle-by-profile
                    "q" #'quit-window))

;; `eval-after-load', not the macro: package-lint warns about the latter in
;; packages, and evil stays optional.
(eval-after-load 'evil #'talktype--usage-evil-setup)

(defun talktype--usage-done (process)
  "Mark the refresh of PROCESS as over, if it is the one being waited for."
  (let ((timer (process-get process 'talktype-timer))
        (buffer (get-buffer talktype--usage-buffer)))
    (when timer (cancel-timer timer))
    (when buffer
      (with-current-buffer buffer
        (when (or (eq talktype--usage-refreshing process)
                  (eq talktype--usage-refreshing t))
          (setq talktype--usage-refreshing nil))
        (force-mode-line-update)))))

(defun talktype--usage-lines ()
  "The line of point, then (WINDOW . LINE) for each window of this buffer."
  (cons (line-number-at-pos (point) t)
        (mapcar (lambda (window)
                  (cons window (line-number-at-pos (window-point window) t)))
                (get-buffer-window-list nil nil t))))

(defun talktype--usage-line-position (line)
  "The position of LINE, or of the last line if the buffer has fewer."
  (save-excursion
    (goto-char (point-min))
    (forward-line (1- line))
    (when (and (eobp) (not (bobp)) (bolp))
      (forward-line -1))
    (point)))

(defun talktype--usage-show (output process)
  "Put OUTPUT of PROCESS into the usage buffer, keeping every point's line."
  (with-current-buffer (get-buffer-create talktype--usage-buffer)
    (let* ((shown (get-buffer-window (current-buffer) t))
           (lines (talktype--usage-lines))
           (inhibit-read-only t))
      (erase-buffer)
      (insert output)
      (goto-char (talktype--usage-line-position (car lines)))
      (unless (derived-mode-p 'talktype-usage-mode)
        (talktype-usage-mode))
      (setq talktype--usage-no-balance
            (process-get process 'talktype-no-balance)
            talktype--usage-by-profile
            (process-get process 'talktype-by-profile)
            talktype--usage-applied (process-get process 'talktype-serial)
            header-line-format talktype--usage-header
            revert-buffer-function #'talktype--usage-revert)
      (dolist (entry (cdr lines))
        (when (window-live-p (car entry))
          (set-window-point (car entry)
                            (talktype--usage-line-position (cdr entry)))))
      ;; A refresh doesn't bring back a view the user closed.
      (when (or shown (not (process-get process 'talktype-refresh)))
        (display-buffer (current-buffer))))))

(defun talktype--usage-sentinel (process _event)
  "Show the output of the usage PROCESS once it has ended.
The summary goes to `talktype--usage-buffer', also when the command
failed after printing it (a config it can't read for the balances);
without output, the echo area says how it ended.  Output older than
what the buffer shows is dropped."
  (unless (process-live-p process)
    (unwind-protect
        (let ((buffer (process-buffer process))
              (output ""))
          (when (buffer-live-p buffer)
            (setq output (with-current-buffer buffer (buffer-string)))
            (kill-buffer buffer))
          (cond
           ((string-empty-p (string-trim output))
            (message "TalkType: %s"
                     (if (eq (process-status process) 'exit)
                         (format "%s exited with %d" talktype-usage-command
                                 (process-exit-status process))
                       (format "%s %s" talktype-usage-command
                               (process-status process)))))
           ((let ((current (get-buffer talktype--usage-buffer)))
              (and current
                   (<= (or (process-get process 'talktype-serial) 0)
                       (buffer-local-value 'talktype--usage-applied current))))
            (message "TalkType: ignored an older usage result"))
           (t
            (talktype--usage-show output process)
            (message "TalkType: usage%s"
                     (if (and (eq (process-status process) 'exit)
                              (/= (process-exit-status process) 0))
                         (format " (%s exited with %d)" talktype-usage-command
                                 (process-exit-status process))
                       "")))))
      (talktype--usage-done process))))

(defun talktype--usage-start (no-balance &optional refresh by-profile)
  "Start `talktype-usage-command' in the background; NO-BALANCE as a prefix.
REFRESH marks a request of `g'; BY-PROFILE adds `--by-profile'.
Return the process (t if none)."
  (let ((buffer (generate-new-buffer " *talktype-usage*")))
    (condition-case err
        (let ((process
               (make-process :name "talktype-usage"
                             :buffer buffer
                             :command (append (list talktype-usage-command)
                                              (and no-balance
                                                   '("--no-balance"))
                                              (and by-profile
                                                   '("--by-profile")))
                             :connection-type 'pipe
                             :noquery t
                             :sentinel #'talktype--usage-sentinel)))
          (when process
            (process-put process 'talktype-no-balance (and no-balance t))
            (process-put process 'talktype-by-profile (and by-profile t))
            (process-put process 'talktype-refresh refresh)
            (process-put process 'talktype-serial
                         (setq talktype--usage-serial
                               (1+ talktype--usage-serial)))
            (when talktype-usage-timeout
              (process-put process 'talktype-timer
                           (run-at-time talktype-usage-timeout nil
                                        (lambda ()
                                          (when (process-live-p process)
                                            (delete-process process)))))))
          (or process t))
      (error
       (kill-buffer buffer)
       (user-error "TalkType: can't run %s: %s"
                   talktype-usage-command (error-message-string err))))))

(defun talktype--usage-revert (&rest _)
  "Read the usage again, as `g' does: same arguments, in the background.
The old text stays meanwhile; a second call while one runs does nothing."
  (talktype--usage-reread talktype--usage-by-profile))

(defun talktype--usage-reread (by-profile)
  "Read the usage again in the background, per profile if BY-PROFILE."
  (if (and talktype--usage-refreshing
           (or (eq talktype--usage-refreshing t)
               (process-live-p talktype--usage-refreshing)))
      (message "TalkType: usage is already being refreshed")
    (setq talktype--usage-refreshing
          (talktype--usage-start talktype--usage-no-balance t by-profile))
    (force-mode-line-update)
    (message "TalkType: refreshing usage...")))

(defun talktype-usage-toggle-by-profile ()
  "In the usage buffer, switch between the sums per provider and per profile.
The profile view adds a profile's engines up (`talktype-usage --by-profile')."
  (interactive)
  (talktype--usage-reread (not talktype--usage-by-profile)))

;;;###autoload
(defun talktype-usage (&optional no-balance)
  "Show TalkType's dictation minutes, estimated cost and balances.
Runs `talktype-usage-command' in the background, since asking the
providers for their balances takes a moment; the summary appears in
the buffer *TalkType usage*, where `g' reads it again with the same
arguments.  With a prefix argument NO-BALANCE, no provider is asked."
  (interactive "P")
  (talktype--usage-start no-balance)
  (message "TalkType: reading usage..."))

;;; Transcribing a file (#263)

(defcustom talktype-command "talktype"
  "The command `talktype-transcribe-file' runs as `COMMAND --file FILE'."
  :type 'string
  :group 'talktype)

(defun talktype--file-message (text)
  "The first line of TEXT, at most 200 characters, for the echo area."
  (let ((line (car (split-string (string-trim (or text "")) "\n" t))))
    (if (and line (> (length line) 200)) (substring line 0 200) line)))

(defun talktype--file-sentinel (process _event)
  "Insert PROCESS's text at the point it was started from, or say why not."
  (when (memq (process-status process) '(exit signal))
    (let* ((out (process-buffer process))
           (err (process-get process 'talktype-stderr))
           (origin (process-get process 'talktype-buffer))
           (marker (process-get process 'talktype-marker))
           (file (process-get process 'talktype-file))
           (status (process-exit-status process)))
      (let ((pipe (and (buffer-live-p err) (get-buffer-process err))))
        (when pipe (while (accept-process-output pipe 0 50))))
      (let ((text (and (buffer-live-p out)
                       (with-current-buffer out
                         (string-trim-right (buffer-string) "\n+"))))
            (problem (and (buffer-live-p err)
                          (with-current-buffer err (buffer-string)))))
        (when (buffer-live-p out) (kill-buffer out))
        (when (buffer-live-p err) (kill-buffer err))
        (cond
         ((not (and (eq (process-status process) 'exit) (eql status 0)))
          (message "TalkType: transcribing %s failed: %s" file
                   (or (talktype--file-message problem)
                       (format "%s exited with %s" talktype-command status))))
         ((string-empty-p (or text ""))
          (message "TalkType: no speech heard in %s" file))
         ((not (buffer-live-p origin))
          (message "TalkType: %s was transcribed, but its buffer is gone" file))
         (t
          (condition-case e
              (with-current-buffer origin
                (undo-boundary)
                (if (= (point) marker)
                    (insert text)
                  (save-excursion (goto-char marker) (insert text)))
                (message "TalkType: inserted the text of %s" file))
            (error (message "TalkType: can't insert the text of %s: %s"
                            file (error-message-string e))))))
        (set-marker marker nil)))))

;;;###autoload
(defun talktype-transcribe-file (file)
  "Transcribe the audio or video FILE and insert the text at point.
Runs `talktype-command' with `--file FILE' in the background (with
the engines, profile, language, vocabulary and replacements of a
dictation), so Emacs stays usable; the text is inserted as one undo
step where point was when you started.  Errors are shown in the echo
area."
  (interactive "fTranscribe file: ")
  (let* ((file (expand-file-name file))
         (out (generate-new-buffer " *talktype-file*"))
         (err (generate-new-buffer " *talktype-file-errors*")))
    (condition-case e
        (let ((process
               (make-process :name "talktype-file"
                             :buffer out
                             :stderr err
                             :command (list talktype-command "--file" file)
                             :connection-type 'pipe
                             :coding 'utf-8
                             :noquery t
                             :sentinel #'talktype--file-sentinel)))
          (when process
            (process-put process 'talktype-stderr err)
            (process-put process 'talktype-buffer (current-buffer))
            (process-put process 'talktype-marker (copy-marker (point)))
            (process-put process 'talktype-file file))
          (message "TalkType: transcribing %s..." (file-name-nondirectory file))
          process)
      (error
       (kill-buffer out)
       (kill-buffer err)
       (user-error "TalkType: can't run %s: %s"
                   talktype-command (error-message-string e))))))

;;; Dictating from Emacs (#274)

(defcustom talktype-ctl-command "talktype-ctl"
  "The command `talktype-dictate' runs to reach the TalkType daemon.
It is run as `COMMAND toggle --emacs SOCKET' and `COMMAND stop'."
  :type 'string
  :group 'talktype)

(defun talktype--server-socket ()
  "The socket file of this Emacs's server, or nil if it has none.
A server on TCP has no socket file to give."
  (require 'server)
  (when (and (fboundp 'server-running-p) (server-running-p)
             (boundp 'server-use-tcp) (not server-use-tcp)
             (boundp 'server-name) (boundp 'server-socket-dir))
    (expand-file-name server-name server-socket-dir)))

(defun talktype--ctl-sentinel (process _event)
  "Say in the echo area what `talktype-ctl' PROCESS answered."
  (when (memq (process-status process) '(exit signal))
    (let* ((out (process-buffer process))
           (err (process-get process 'talktype-stderr))
           (status (process-exit-status process))
           (answer (and (buffer-live-p out)
                        (with-current-buffer out (string-trim (buffer-string)))))
           (problem (and (buffer-live-p err)
                         (with-current-buffer err (string-trim (buffer-string)))))
           (json (and answer (not (string-empty-p answer))
                      (ignore-errors
                        (json-parse-string answer :object-type 'alist)))))
      (when (buffer-live-p out) (kill-buffer out))
      (when (buffer-live-p err) (kill-buffer err))
      (cond
       ((and (eq (process-status process) 'exit) (eql status 0))
        (let ((state (cdr (assq 'state json))))
          (message "TalkType: %s"
                   (if (equal state "recording") "recording..." (or state "ok")))))
       (t
        (message "TalkType: %s"
                 (or (and json (cdr (assq 'error json)))
                     (talktype--file-message problem)
                     (format "%s exited with %s" talktype-ctl-command status))))))))

(defun talktype--ctl (&rest args)
  "Run `talktype-ctl-command' with ARGS in the background.
Its answer or its error is shown in the echo area; a command that can't
run is a `user-error'."
  (let ((out (generate-new-buffer " *talktype-ctl*"))
        (err (generate-new-buffer " *talktype-ctl-errors*")))
    (condition-case e
        (let ((process (make-process :name "talktype-ctl"
                                     :buffer out
                                     :stderr err
                                     :command (cons talktype-ctl-command args)
                                     :connection-type 'pipe
                                     :coding 'utf-8
                                     :noquery t
                                     :sentinel #'talktype--ctl-sentinel)))
          (when process (process-put process 'talktype-stderr err))
          process)
      (error
       (kill-buffer out)
       (kill-buffer err)
       (user-error "TalkType: can't run %s: %s"
                   talktype-ctl-command (error-message-string e))))))

;;;###autoload
(defun talktype-dictate ()
  "Start dictating into Emacs, or stop the dictation that is running.
Asks the TalkType daemon (`talktype-ctl-command'), which records and
writes the words back through this Emacs's server: it needs no global
key and no window lookup, so it works on Wayland.  The server must
run (`server-start').  No key is bound; for example:

  (global-set-key (kbd \"C-c d\") #\\='talktype-dictate)

A daemon that is not running, or a busy one, is said in the echo area."
  (interactive)
  (let ((socket (talktype--server-socket)))
    (unless socket
      (user-error
       "TalkType: Emacs has no socket server to write back to; run M-x server-start"))
    (talktype--ctl "toggle" "--emacs" socket)))

;;;###autoload
(defun talktype-dictate-stop ()
  "Stop the dictation `talktype-dictate' started."
  (interactive)
  (talktype--ctl "stop"))

;;; Status in the mode line (#183)

(defvar talktype-mode)                  ; the minor mode below
(declare-function talktype--transient "talktype")
(declare-function image-flush "image")
(declare-function file-notify-add-watch "filenotify")
(declare-function file-notify-rm-watch "filenotify")
(declare-function file-notify-valid-p "filenotify")
(declare-function url-retrieve-synchronously "url")
(defvar url-http-response-status)

(defcustom talktype-service-command
  '("systemctl" "--user" "is-active" "talktype")
  "The command that prints the state of TalkType's service.
`talktype-mode' runs it in the background every
`talktype-status-interval' seconds; \"active\" shows the profile and
language, \"inactive\" or \"failed\" shows `TT:off'.  nil: the
service state is not asked."
  :type '(choice (repeat string) (const :tag "Don't ask" nil))
  :group 'talktype)

(defun talktype--positive-number-p (value)
  "Non-nil if VALUE is a number above 0."
  (and (numberp value) (> value 0)))

(defcustom talktype-status-interval 30
  "Seconds between two checks of the service state in `talktype-mode'.
A number above 0; `talktype-mode' refuses to start with another value."
  :type '(restricted-sexp :tag "Seconds, above 0"
                          :match-alternatives (talktype--positive-number-p))
  :group 'talktype)

(defcustom talktype-config-directory "~/.config/talktype"
  "TalkType's config directory, where `talktype-mode' watches for changes.
A change of language.yaml, profile.yaml (the active profile's link) or
config.yaml reads the profile and language again."
  :type 'directory
  :group 'talktype)

(defconst talktype--status-files '("language.yaml" "profile.yaml" "config.yaml")
  "Files in `talktype-config-directory' whose change `talktype-mode' reads.")

(defvar talktype--service-state nil
  "The service state as `talktype-service-command' printed it; nil if unknown.")

(defvar talktype--status-listing nil
  "What `talktype-profile --json' printed last, as an alist; nil if unknown.")

(defvar talktype--status-processes nil
  "The status processes `talktype-mode' runs, as (NAME . PROCESS).")

(defvar talktype--status-again nil
  "Names of status processes asked for again while they ran.")

(defvar talktype--status-timer nil
  "The timer that asks for the service state while `talktype-mode' is on.")

(defvar talktype--status-watch nil
  "The `file-notify' watch on `talktype-config-directory', or nil.")

(defvar talktype--status-reported nil
  "Commands whose failure to start `talktype-mode' has reported already.")

(defconst talktype--service-running
  '("active" "activating" "reloading" "refreshing")
  "Service states that count as running, as `profile_cli.RUNNING' has them.")

(defconst talktype--status-element '(:eval (talktype--status-lighter))
  "Element of `global-mode-string' while `talktype-mode' is on.")

(defcustom talktype-status-abbreviations
  '(("-live\\'" . "")
    ("-after-stop\\'" . "·stop")
    ("elevenlabs" . "11L")
    ("deepgram" . "DG")
    ("gemini" . "Gem")
    ("mistral" . "Mis")
    ("openai" . "OAI")
    ("nemotron" . "Nem")
    ("parakeet" . "Pk")
    ("speechmatics" . "SM")
    ("soniox" . "Snx")
    ("assemblyai" . "AAI")
    ("gladia" . "Gla"))
  "How `talktype-mode' shortens the profile's name in the mode line.
An alist of (REGEXP . REPLACEMENT), applied in order with
`replace-regexp-in-string' to the last part of the profile's path, each
rule to what the rules before it left; unanchored regexps match inside
names too (my-openai-proxy shows as my-OAI-proxy):
api/elevenlabs-live shows as \" TT:11L/de\".  A replacement may be an
icon, such as a Nerd Font glyph.  nil shows the full names; a name the
abbreviations leave empty is shown in full.  The tooltip always names
the whole profile path."
  :type '(alist :key-type (regexp :tag "Regexp")
                :value-type (string :tag "Replacement"))
  :group 'talktype)

(defun talktype--status-parts ()
  "The status from what was read last: `off', nil, or (PROFILE LANGUAGE).
PROFILE is the active profile's path, nil without one."
  (let ((service talktype--service-state)
        (listing talktype--status-listing))
    (cond
     ((and service (not (member service talktype--service-running))) 'off)
     ((not listing) nil)
     (t
      (let ((state (alist-get 'state listing))
            (active (alist-get 'active listing))
            (info (alist-get 'language listing)))
        (list (unless (or (null active) (member state '("none" "missing")))
                active)
              (cond ((alist-get 'error info) "?")
                    ((alist-get 'language info))
                    (t "auto"))))))))

(defun talktype--status-short (profile)
  "Return PROFILE's name in its mode line form.
The name is shortened by `talktype-status-abbreviations'.
The full name if the rules leave nothing or can't be applied: the mode
line calls this at every redisplay, where an error would repeat."
  (let ((name (file-name-nondirectory profile)))
    (condition-case nil
        (let ((short name))
          (pcase-dolist (`(,regexp . ,replacement) talktype-status-abbreviations)
            (setq short (replace-regexp-in-string regexp replacement short t t)))
          (if (string-empty-p short) name short))
      (error name))))

(defcustom talktype-status-icons t
  "Non-nil: show the providers' logos in the lighter of a graphical frame.
Only logos fetched before by `talktype-fetch-icons' are shown; an
abbreviation without one, a text terminal, or an image Emacs can't
show keeps the text of `talktype-status-abbreviations'."
  :type 'boolean
  :group 'talktype)

(defcustom talktype-status-icon-urls
  '(("11L" . "https://elevenlabs.io/apple-icon.png")
    ("DG" . "https://deepgram.com/icon.svg")
    ("Gem" . "https://www.gstatic.com/lamda/images/gemini_sparkle_4g_512_lt_f94943af3be039176192d.png")
    ("Mis" . "https://mistral.ai/favicon.svg")
    ("OAI" . "https://openai.com/apple-icon.png")
    ("Nem" . "https://www.nvidia.com/content/dam/en-zz/Solutions/about-nvidia/logo-and-brand/01-nvidia-logo-vert-500x200-2c50-d@2x.png")
    ("Pk" . "https://www.nvidia.com/content/dam/en-zz/Solutions/about-nvidia/logo-and-brand/01-nvidia-logo-vert-500x200-2c50-d@2x.png")
    ("SM" . "https://www.speechmatics.com/apple-touch-icon.png")
    ("Snx" . "https://soniox.com/icons/apple-touch-icon.png")
    ("AAI" . "https://avatars.githubusercontent.com/u/24515738?s=128")
    ("Gla" . "https://www.gladia.io/favicon.svg"))
  "Where `talktype-fetch-icons' gets the logo for each abbreviation.
An alist of (ABBREVIATION . URL): ABBREVIATION is text that
`talktype-status-abbreviations' leaves in the lighter, URL a PNG or SVG
image on the vendor's own site.  The logos are the vendors' marks; they
are downloaded only when `talktype-fetch-icons' is run, never by the
mode line."
  :type '(alist :key-type (string :tag "Abbreviation")
                :value-type (string :tag "URL"))
  :group 'talktype)

(defun talktype--default-icon-directory ()
  "$XDG_CACHE_HOME/talktype/icons/, or ~/.cache/talktype/icons/ without it.
An empty XDG_CACHE_HOME counts as unset, as the XDG spec has it."
  (let ((cache (getenv "XDG_CACHE_HOME")))
    (expand-file-name "talktype/icons/"
                      (if (or (null cache) (string-empty-p cache))
                          "~/.cache/"
                        (file-name-as-directory cache)))))

(defcustom talktype-icon-directory (talktype--default-icon-directory)
  "Directory where `talktype-fetch-icons' keeps the logos.
$XDG_CACHE_HOME/talktype/icons/, else ~/.cache/talktype/icons/."
  :type 'directory
  :group 'talktype)

(defcustom talktype-status-icon-height nil
  "Height of a logo in the lighter in pixels; nil for the frame's line height."
  :type '(choice (const :tag "Line height" nil) integer)
  :group 'talktype)

(defcustom talktype-status-icon-light-background
  '("11L" "OAI" "SM" "Snx" "AAI" "Nem" "Pk")
  "Abbreviations whose logo is a PNG on a white square.
With `talktype-status-icon-style' `adapt', their white turns
transparent, and on a dark mode line their dark parts are lightened
toward the mode line's foreground, hues kept, so no white tile shows.
A listed logo that is an SVG is drawn as it is."
  :type '(repeat (string :tag "Abbreviation"))
  :group 'talktype)

(defcustom talktype-status-icon-style 'adapt
  "How the logos of `talktype-status-icon-light-background' are drawn.
`adapt': without their white, and lightened on a dark mode line;
`original': as the files are."
  :type '(choice (const :tag "Adapted to the mode line" adapt)
                 (const :tag "As the files are" original))
  :group 'talktype)

(defvar talktype--status-icons (make-hash-table :test #'equal)
  "Images of the logos, made once.
Keys are (ABBREVIATION HEIGHT DIRECTORY MATRIX), MATRIX the filter's
values or nil; values an image or `none'.  Emptied by
`talktype-fetch-icons', `talktype-reload-icons' and a theme change.")

(defconst talktype--luminance-weights '(0.2126 0.7152 0.0722)
  "Weights of red, green and blue in a colour's luminance.")

(defun talktype--color-rgb (color)
  "COLOR as (R G B), each 0 to 1, or nil for none Emacs can name.
#RRGGBB is read exactly, also on a text terminal, which would round it
to its own colours; other names through the drawn window's frame."
  (and (stringp color)
       (not (string-prefix-p "unspecified" color))
       (let ((case-fold-search t))
         (if (string-match (concat "\\`#\\([[:xdigit:]]\\{2\\}\\)"
                                   "\\([[:xdigit:]]\\{2\\}\\)"
                                   "\\([[:xdigit:]]\\{2\\}\\)\\'")
                           color)
             (mapcar (lambda (group)
                       (/ (string-to-number (match-string group color) 16) 255.0))
                     '(1 2 3))
           (ignore-errors (color-name-to-rgb color (window-frame)))))))

(defvar talktype--status-matrices (make-hash-table :test #'equal)
  "Filter values by the mode line's (BACKGROUND FOREGROUND) colour names.
Values are a string or `none'; redisplay then only looks up the faces.
Emptied with `talktype--status-icons'.")

(defun talktype--status-mode-line-face ()
  "Return the face of the drawn window's mode line.
`mode-line-active' or `mode-line-inactive' (Emacs 29 and later), else
`mode-line'."
  (cond ((not (facep 'mode-line-active)) 'mode-line)
        ((and (fboundp 'mode-line-window-selected-p)
              (not (mode-line-window-selected-p)))
         'mode-line-inactive)
        (t 'mode-line-active)))

(defun talktype--icon-matrix (background foreground)
  "The feColorMatrix values under a mode line of BACKGROUND and FOREGROUND.
Colour names; nil for a BACKGROUND Emacs can't name.  The alpha row,
-r-g-b+3a, makes white transparent, and so any near-white inside a logo
and part of its light edges.  On a dark mode line (luminance below 0.5)
each colour row is c - F*(l.rgb) + F, F the foreground's component
\(white without one): black becomes the foreground, white stays white,
hues stay; on a light one the colours stay."
  (let ((background (talktype--color-rgb background)))
    (when background
      (let ((rows
             (if (< (apply #'+ (cl-mapcar #'* talktype--luminance-weights
                                          background))
                    0.5)
                 (cl-loop
                  for f in (or (talktype--color-rgb foreground) '(1.0 1.0 1.0))
                  for i from 0
                  collect (append
                           (cl-loop for l in talktype--luminance-weights
                                    for j from 0
                                    collect (- (if (= i j) 1 0) (* f l)))
                           (list 0 f)))
               '((1 0 0 0 0) (0 1 0 0 0) (0 0 1 0 0)))))
        (mapconcat (lambda (value) (format "%.5g" value))
                   (apply #'append (append rows '((-1 -1 -1 3 0))))
                   " ")))))

(defun talktype--status-icon-matrix (abbreviation)
  "The feColorMatrix values for ABBREVIATION's logo, or nil for none.
Only for a logo of `talktype-status-icon-light-background' with the
style `adapt', by `talktype--icon-matrix' for the colours of the drawn
window's mode line, in that window's frame."
  (when (and (eq talktype-status-icon-style 'adapt)
             (member abbreviation talktype-status-icon-light-background))
    (let* ((frame (window-frame))
           (face (talktype--status-mode-line-face))
           (key (list (face-background face frame t)
                      (face-foreground face frame t)))
           (matrix (gethash key talktype--status-matrices)))
      (unless matrix
        (setq matrix (or (apply #'talktype--icon-matrix key) 'none))
        (puthash key matrix talktype--status-matrices))
      (and (not (eq matrix 'none)) matrix))))

(defun talktype--png-number (data offset)
  "The big-endian 32-bit number at OFFSET of the unibyte string DATA."
  (cl-loop for i from offset below (+ offset 4)
           for number = (aref data i) then (+ (* number 256) (aref data i))
           finally return number))

(defun talktype--icon-filtered (file matrix)
  "SVG data drawing the PNG FILE through feColorMatrix MATRIX, or nil.
nil for a FILE that is no whole PNG, as `talktype--icon-type' checks
it, with a size in its header."
  (let ((data (with-temp-buffer
                (set-buffer-multibyte nil)
                (insert-file-contents-literally file)
                (buffer-string))))
    (when (eq (talktype--icon-type data) 'png)
      (let ((width (talktype--png-number data 16))
            (height (talktype--png-number data 20)))
        (when (and (> width 0) (> height 0))
          (concat
           (format (concat "<svg xmlns=\"http://www.w3.org/2000/svg\""
                           " xmlns:xlink=\"http://www.w3.org/1999/xlink\""
                           " width=\"%d\" height=\"%d\" viewBox=\"0 0 %d %d\">"
                           "<filter id=\"talktype\" color-interpolation-filters=\"sRGB\">"
                           "<feColorMatrix type=\"matrix\" values=\"%s\"/></filter>"
                           "<image width=\"%d\" height=\"%d\" filter=\"url(#talktype)\""
                           " xlink:href=\"data:image/png;base64,")
                   width height width height matrix width height)
           (base64-encode-string data t)
           "\"/></svg>"))))))


(defun talktype--icon-slug (abbreviation)
  "The file name, without extension, of ABBREVIATION's logo.
Letters, digits, - and _ stay; every other byte becomes %XX, so two
abbreviations never share a file."
  (replace-regexp-in-string
   "[^A-Za-z0-9_-]"
   (lambda (char)
     (mapconcat (lambda (byte) (format "%%%02X" byte))
                (encode-coding-string char 'utf-8) ""))
   abbreviation t t))

(defun talktype--icon-file (abbreviation)
  "The cached logo of ABBREVIATION: (FILE . TYPE), or nil without one."
  (let ((base (expand-file-name (talktype--icon-slug abbreviation)
                                talktype-icon-directory)))
    (seq-some (lambda (type)
                (let ((file (concat base "." (symbol-name type))))
                  (and (file-readable-p file) (cons file type))))
              '(png svg))))

(defun talktype--status-icon (abbreviation)
  "The image of ABBREVIATION's logo for the selected window's frame, or nil.
Made once per height and mode line colours (see
`talktype-status-icon-style') and kept in `talktype--status-icons', so
redisplay reads no file again; files changed by hand are seen after
`talktype-reload-icons'."
  (let* ((height (or talktype-status-icon-height
                     (frame-char-height (window-frame))))
         (matrix (ignore-errors (talktype--status-icon-matrix abbreviation)))
         (key (list abbreviation height talktype-icon-directory matrix))
         (image (gethash key talktype--status-icons)))
    (unless image
      (setq image
            (or (condition-case nil
                    (pcase (talktype--icon-file abbreviation)
                      (`(,file . ,type)
                       (and (image-type-available-p type)
                            (let ((svg (and matrix (eq type 'png)
                                            (image-type-available-p 'svg)
                                            (talktype--icon-filtered file matrix))))
                              (if svg
                                  (create-image svg 'svg t
                                                :height height :ascent 'center)
                                (create-image file type nil
                                              :height height :ascent 'center))))))
                  (error nil))
                'none))
      (puthash key image talktype--status-icons))
    (and (not (eq image 'none)) image)))

(defun talktype--status-icons-wanted ()
  "Return non-nil if the lighter of the selected window's frame has logos.
The mode line evaluates its elements with the window drawn selected, so
a text terminal of the same Emacs keeps the text."
  (and talktype-status-icons (display-graphic-p (window-frame))))

(defun talktype--abbreviation-regexp (abbreviation)
  "A regexp for ABBREVIATION as a whole part of a name.
Not inside a longer word: Gem gets no logo in Gemini, Pk none in Pkg."
  (concat "\\(?:\\`\\|[^[:alnum:]]\\)\\(" (regexp-quote abbreviation)
          "\\)\\(?:[^[:alnum:]]\\|\\'\\)"))

(defun talktype--status-iconify (short)
  "SHORT with each abbreviation that has a logo shown as that logo.
The text stays underneath the image.  SHORT itself on any error: the
mode line calls this at every redisplay."
  (condition-case nil
      (save-match-data
        (let ((result (copy-sequence short))
              (case-fold-search nil))
          (pcase-dolist (`(,abbreviation . ,_url) talktype-status-icon-urls)
            (when (and (stringp abbreviation) (not (string-empty-p abbreviation)))
              (let ((image nil) (start 0)
                    (regexp (talktype--abbreviation-regexp abbreviation)))
                (while (string-match regexp result start)
                  (let ((from (match-beginning 1)) (to (match-end 1)))
                    (unless (text-property-not-all from to 'display nil result)
                      (when (or image (setq image (talktype--status-icon abbreviation)))
                        (put-text-property from to 'display image result)))
                    ;; The separator after it may start the next one.
                    (setq start to))))))
          result))
    (error short)))

(defun talktype--icon-type (data)
  "The image type of DATA, a unibyte string: `png', `svg', or nil.
A PNG needs its signature, an IHDR chunk first and an IEND chunk at the
end, so a cut-off download is refused.  An SVG's first element, after
an XML declaration, comments and a DOCTYPE, must be <svg>, and it must
close with </svg>: a site's HTML error page, even with an SVG inside,
is not taken.  An SVG using CSS variables, var(--x), is refused too:
librsvg 2.52 draws nothing for them, as openai.com's favicon.svg showed.
The check is plain text, so var( anywhere (a <desc>, a newer librsvg
that would draw it) refuses the file as well; such a logo can still be
put into `talktype-icon-directory' by hand."
  (let ((case-fold-search nil))
    (cond
     ((string-prefix-p "\211PNG\r\n\032\n" data)
      (and (> (length data) 32)
           (string= (substring data 12 16) "IHDR")
           (string-match-p "IEND\256B`\202\\'" data)
           'png))
     ((let ((case-fold-search t)
            (prolog (concat "\\`\\(?:\357\273\277\\)?"
                            "\\(?:[ \t\r\n]+"
                            "\\|<\\?xml[^>]*\\?>"
                            "\\|<!--\\(?:[^-]\\|-[^-]\\)*-->"
                            "\\|<!DOCTYPE[ \t\r\n]+svg[^>]*>\\)*"
                            "<svg[ \t\r\n/>]")))
        (and (string-match-p prolog data)
             ;; Not \_<: that depends on the current buffer's syntax table.
             (not (string-match-p
                   "\\(?:\\`\\|[^[:alnum:]_-]\\)var[ \t\r\n]*(" data))
             ;; After the root only what XML allows there: space,
             ;; comments and processing instructions.
             (string-match-p (concat "</svg>"
                                     "\\(?:[ \t\r\n]+"
                                     "\\|<!--\\(?:[^-]\\|-[^-]\\)*-->"
                                     "\\|<\\?[^>]*\\?>\\)*\\'")
                             data)))
      'svg))))

(defvar talktype-icon-timeout 15
  "Seconds `talktype-fetch-icons' waits for one logo; \\[keyboard-quit] stops it.")

(defvar url-current-object)
(declare-function url-type "url-parse")
(declare-function image-flush "image")

(defun talktype--icon-download (url)
  "Download URL: (TYPE . DATA), DATA a unibyte PNG or SVG.
Signals an error for a URL that isn't https, a redirect away from
https, no answer, a status other than 200, or anything but a whole PNG
or SVG (a site's HTML error page, an .ico)."
  (unless (string-prefix-p "https://" url) (error "not an https URL"))
  (let ((buffer (url-retrieve-synchronously url t t talktype-icon-timeout)))
    (unless buffer (error "No answer"))
    (unwind-protect
        (with-current-buffer buffer
          (let ((final (bound-and-true-p url-current-object)))
            (when (and final (not (equal (url-type final) "https")))
              (error "Redirected away from https")))
          (let ((status (bound-and-true-p url-http-response-status)))
            (unless (eql status 200) (error "HTTP %s" (or status "?"))))
          (set-buffer-multibyte nil)
          (goto-char (point-min))
          (unless (re-search-forward "\r?\n\r?\n" nil t) (error "No body"))
          (let* ((data (buffer-substring-no-properties (point) (point-max)))
                 (type (talktype--icon-type data)))
            (unless type (error "not a PNG or SVG image"))
            (cons type data)))
      (kill-buffer buffer))))

(defun talktype--icon-write (abbreviation type data)
  "Keep DATA, a TYPE image, as ABBREVIATION's logo; replaced atomically."
  (make-directory talktype-icon-directory t)
  (let* ((base (expand-file-name (talktype--icon-slug abbreviation)
                                 talktype-icon-directory))
         (target (concat base "." (symbol-name type)))
         (temp (make-temp-file (concat base ".part") nil
                               (concat "." (symbol-name type)))))
    (unwind-protect
        (progn
          (let ((coding-system-for-write 'no-conversion))
            (write-region data nil temp nil 'silent))
          (rename-file temp target t))
      (when (file-exists-p temp) (delete-file temp)))
    (dolist (other '(png svg))
      (let ((file (concat base "." (symbol-name other))))
        (unless (or (eq other type) (not (file-exists-p file)))
          (delete-file file))))
    target))

(defun talktype-reload-icons ()
  "Forget the logos' images, so the lighter will read the files again.
For logos put into `talktype-icon-directory' by hand or by another
Emacs; `talktype-fetch-icons' does this itself.  Emacs's own cache of
the decoded images is flushed too, or a file replaced under the same
name would still show the old picture."
  (interactive)
  (maphash (lambda (_key image)
             (unless (eq image 'none)
               (ignore-errors (image-flush image t))))
           talktype--status-icons)
  (clrhash talktype--status-icons)
  (clrhash talktype--status-matrices)
  (force-mode-line-update t))

(defun talktype--status-theme-changed (&rest _theme)
  "Forget the logos' images after a theme change, to draw them anew.
On `enable-theme-functions' and `disable-theme-functions' while
`talktype-mode' is on."
  (talktype-reload-icons))

;;;###autoload
(defun talktype-fetch-icons ()
  "Download the providers' logos of `talktype-status-icon-urls'.
They go into `talktype-icon-directory'; `talktype-mode' shows them in
graphical frames.  The only place TalkType's Emacs side goes to the
network, over https only; each URL is fetched once.  The echo area
names what worked and what didn't."
  (interactive)
  (require 'url)
  (let (fetched failed (answers nil))
    (pcase-dolist (`(,abbreviation . ,url) talktype-status-icon-urls)
      (condition-case error
          (let ((answer (cdr (assoc url answers))))
            (unless answer
              ;; (ok TYPE . DATA) or (error . ERROR), once per URL.
              (setq answer (condition-case error
                               (cons 'ok (talktype--icon-download url))
                             (error (cons 'error error))))
              (push (cons url answer) answers))
            (pcase answer
              (`(error . ,error) (signal (car error) (cdr error)))
              (`(ok ,type . ,data)
               (talktype--icon-write abbreviation type data)
               (push abbreviation fetched))))
        (error (push (format "%s (%s)" abbreviation (error-message-string error))
                     failed))))
    (talktype-reload-icons)
    (message "TalkType logos: %s%s"
             (if fetched (concat "fetched " (string-join (nreverse fetched) ", "))
               "none fetched")
             (if failed (concat "; failed " (string-join (nreverse failed) ", ")) ""))))

(defun talktype--status-text (&optional parts icons)
  "Return the status text for the mode line, from what was read last.
PARTS is `talktype--status-parts', read if not given.  ICONS non-nil
shows the logos fetched by `talktype-fetch-icons' for the profile's
name.  Never runs a process: the mode line asks for it at every
redisplay."
  (pcase (or parts (talktype--status-parts))
    ('off " TT:off")
    ('nil " TT:?")
    (`(,profile ,language)
     (format " TT:%s/%s"
             (if profile
                 (let ((short (talktype--status-short profile)))
                   (if icons (talktype--status-iconify short) short))
               "none")
             language))))

(defun talktype--status-help (&optional parts)
  "The tooltip of the status: the whole profile path and the language.
PARTS as for `talktype--status-text'."
  (pcase (or parts (talktype--status-parts))
    ('off "TalkType: not running; mouse-1: menu")
    ('nil "TalkType: profile and language not read yet; mouse-1: menu")
    (`(,profile ,language)
     (format "TalkType: %s, language %s; mouse-1: menu"
             (or profile "no profile") language))))

(defvar talktype--status-mouse-map
  (let ((map (make-sparse-keymap)))
    (define-key map [mode-line mouse-1] #'talktype-status-menu)
    (define-key map [mode-line mouse-3] #'talktype-status-menu)
    map)
  "Keymap of the status in the mode line.")

(defun talktype--status-lighter ()
  "The status for the mode line, clickable."
  (let ((parts (talktype--status-parts)))
    (propertize (talktype--status-text parts (talktype--status-icons-wanted))
                'help-echo (talktype--status-help parts)
                'mouse-face 'mode-line-highlight
                'local-map talktype--status-mouse-map)))

;;; The menu of the lighter (#213)

(defun talktype--menu-profile-items ()
  "The Profile submenu's items, from the cached listing; runs no process.
Profiles are grouped by folder (`groups'), the active one is a ticked
radio item.  \"none\" is always offered."
  (let ((listing talktype--status-listing))
    (if (not listing)
        (list ["not read yet" ignore :active nil])
      (let* ((state (alist-get 'state listing))
             ;; "file": a regular profile.yaml, so nothing is ticked.
             (active (cond ((equal state "file") nil)
                           ((member state '("none" "missing")) "none")
                           (t (or (alist-get 'active listing) "none"))))
             (item (lambda (name)
                     (vector (file-name-nondirectory name)
                             `(talktype-switch-profile ,name)
                             :style 'radio :selected (equal name active)
                             ;; A regular profile.yaml: `use' refuses.
                             :active (not (equal state "file")))))
             (items nil))
        (pcase-dolist (`(,folder . ,names) (alist-get 'groups listing))
          ;; The empty folder (profiles/NAME.yaml) needs a label: GTK
          ;; draws a submenu with an empty one as a separator.
          (let ((label (if (symbolp folder) (symbol-name folder) folder)))
            (push (cons (if (string-empty-p label) "Top-level profiles" label)
                        (mapcar item names))
                  items)))
        (setq items (nreverse items))
        ;; Without groups, the flat list.
        (when (and (null items) (alist-get 'profiles listing))
          (setq items (mapcar item (alist-get 'profiles listing))))
        (append items (list "--" (funcall item "none")))))))

(defun talktype--menu-language-items ()
  "The Language submenu's items, from the cached listing; runs no process."
  (if (not talktype--status-listing)
      (list ["not read yet" ignore :active nil])
    (let* ((info (alist-get 'language talktype--status-listing))
           (unknown (alist-get 'error info))
           (current (or (alist-get 'language info) "auto")))
      ;; An unreadable config: nothing is ticked, as the lighter shows ?.
      (append
       (mapcar (lambda (code)
                 (vector code `(talktype-set-language ,code)
                         :style 'radio
                         :selected (and (not unknown) (equal code current))))
               ;; The current code too, when only its base is a choice
               ;; (en-GB with en); not a stale one, which the engine
               ;; lacks and `talktype-set-language' would refuse.
               (delete-dups
                (append (list "auto")
                        (and (not unknown) (stringp current)
                             (null (alist-get 'stale info))
                             (list current))
                        (alist-get 'choices info))))
       ;; Drop the override: the profile's or config's language again.
       (list "--" (vector "none" '(talktype-set-language "none")))))))

(defun talktype--status-menu ()
  "The lighter's menu as an `easy-menu' definition, built from the cache."
  `("TalkType"
    ("Profile" ,@(talktype--menu-profile-items))
    ("Language" ,@(talktype--menu-language-items))
    ["Usage and cost" talktype-usage]
    ["Services" talktype-status-click]
    "--"
    ["Reload logos" talktype-reload-icons]
    ["Fetch logos" talktype-fetch-icons]
    "--"
    ["Turn off the lighter" (talktype-mode -1)]))

(defun talktype--menu-keymap ()
  "The lighter's menu as a keymap for `popup-menu'."
  (easy-menu-create-menu "TalkType" (cdr (talktype--status-menu))))

(defun talktype-status-menu (event)
  "Pop up the lighter's menu at EVENT: profile, language, usage, services."
  (interactive "e")
  ;; Read again in the background, so the next menu knows profiles
  ;; added since: the watch ignores profile files.  Never waits.
  (talktype--status-refresh)
  (popup-menu (talktype--menu-keymap) event))

(defun talktype-mode-off ()
  "Turn `talktype-mode' off."
  (interactive)
  (talktype-mode -1))

(defconst talktype--dispatch-suffixes
  '(("p" "Profile" talktype-switch-profile)
    ("l" "Language" talktype-set-language)
    ("t" "Toggle language" talktype-toggle-language)
    ("u" "Usage and cost" talktype-usage)
    ("s" "Services" talktype-status-click)
    ("r" "Reload logos" talktype-reload-icons)
    ("f" "Fetch logos" talktype-fetch-icons)
    ("o" "Turn off the lighter" talktype-mode-off))
  "The suffixes of `talktype-dispatch': key, description, command.")

;;;###autoload
(defun talktype-dispatch ()
  "Show TalkType's actions in a `transient' prefix.
Without transient, the lighter's menu pops up at point."
  (interactive)
  (if (require 'transient nil t)
      (progn
        (unless (fboundp 'talktype--transient)
          ;; The macro's name is built at run time: transient is optional
          ;; (Emacs 27.1 lacks it), and package-lint rejects its name in
          ;; the source of a package that does not require it.
          (eval (list (intern "transient-define-prefix") 'talktype--transient
                      nil "TalkType's actions."
                      (vconcat '(:description "TalkType")
                               talktype--dispatch-suffixes))
                t))
        (funcall 'talktype--transient))
    (talktype--status-refresh)
    (popup-menu (talktype--menu-keymap) (posn-at-point))))

(defun talktype-status-click ()
  "Show the user's services (`daemons'), where TalkType's is started and stopped."
  (interactive)
  (if (fboundp 'daemons)
      (call-interactively #'daemons)
    (message "TalkType: service %s, profile/language%s"
             (or talktype--service-state "unknown")
             (talktype--status-text))))

(defun talktype--status-take-listing (output code)
  "Keep the profile and language from OUTPUT, `talktype-profile --json'.
CODE is its exit code; anything but 0, or OUTPUT that is no JSON
object, makes them unknown."
  (setq talktype--status-listing
        (and (eq code 0) output
             (condition-case nil
                 (let ((json-object-type 'alist)
                       (json-array-type 'list)
                       (json-key-type 'symbol)
                       (json-null nil)
                       (json-false nil))
                   (let ((data (json-read-from-string output)))
                     (and (consp data) data)))
               (error nil))))
  (force-mode-line-update t))

(defun talktype--status-take-service (output _code)
  "Keep the service state, the first word of OUTPUT; nil OUTPUT: unknown."
  (setq talktype--service-state
        (and output (car (split-string output))))
  (force-mode-line-update t))

(defun talktype--status-run (name command handler)
  "Run COMMAND in the background as status process NAME.
HANDLER gets its output and exit code (nil unless it exited) once it
has ended, if `talktype-mode' is still on.  While NAME runs, it is
not started again but once more after it has ended."
  (if (process-live-p (alist-get name talktype--status-processes))
      (cl-pushnew name talktype--status-again)
    (let ((buffer (generate-new-buffer (format " *talktype-%s*" name)))
          (errors (generate-new-buffer (format " *talktype-%s-errors*" name))))
      (condition-case err
          (process-put
           (setf (alist-get name talktype--status-processes)
                 (make-process
                 :name (format "talktype-%s" name)
                 :buffer buffer
                 :stderr errors
                 :command command
                 :connection-type 'pipe
                 :noquery t
                 :sentinel
                 (lambda (process _event)
                   (unless (process-live-p process)
                     (let ((output (and (buffer-live-p buffer)
                                        (with-current-buffer buffer
                                          (buffer-string))))
                           (code (and (eq (process-status process) 'exit)
                                      (process-exit-status process))))
                       (when (buffer-live-p buffer) (kill-buffer buffer))
                       (when (buffer-live-p errors) (kill-buffer errors))
                       (when (eq (alist-get name talktype--status-processes)
                                 process)
                         (setf (alist-get name talktype--status-processes
                                          nil t)
                               nil)
                         (when talktype-mode
                           (with-demoted-errors "TalkType status: %S"
                             (funcall handler output code))
                           (when (memq name talktype--status-again)
                             (setq talktype--status-again
                                   (delq name talktype--status-again))
                             (talktype--status-run name command handler)))))))))
           'talktype-errors errors)
        (error
         (kill-buffer buffer)
         (kill-buffer errors)
         (unless (member command talktype--status-reported)
           (push command talktype--status-reported)
           (message "TalkType: can't run %s for the mode line: %s"
                    (car command) (error-message-string err)))
         (funcall handler nil nil))))))

(defun talktype--status-refresh (&optional service-only)
  "Read the status again in the background, if `talktype-mode' is on.
With SERVICE-ONLY, only the service state.  Also repairs
`global-mode-string' (`talktype--global-guard'), in case a package
put a symbol in front since."
  (when talktype-mode
    (talktype--global-guard)
    (unless service-only
      (talktype--status-run 'profile (list talktype-profile-command "--json")
                            #'talktype--status-take-listing))
    (when talktype-service-command
      (talktype--status-run 'service talktype-service-command
                            #'talktype--status-take-service))))

(defun talktype--status-watch-start ()
  "Watch `talktype-config-directory', unless a live watch does already.
Nil when it does not exist or cannot be watched."
  (unless (and talktype--status-watch
               (file-notify-valid-p talktype--status-watch))
    (when talktype--status-watch
      (ignore-errors (file-notify-rm-watch talktype--status-watch)))
    (setq talktype--status-watch
          (and (file-directory-p talktype-config-directory)
               (require 'filenotify nil t)
               (condition-case nil
                   (file-notify-add-watch
                    (expand-file-name talktype-config-directory)
                    '(change) #'talktype--status-file-changed)
                 (error nil)))))
  talktype--status-watch)

(defun talktype--status-tick ()
  "Check the service, and the profile too when no watch is live.
A directory made since, or a watch that died, is watched again."
  (talktype--status-refresh (and (talktype--status-watch-start) t)))

(defun talktype--status-file-changed (event)
  "Read the status again if EVENT concerns one of `talktype--status-files'."
  (when (seq-some (lambda (file)
                    (and (stringp file)
                         (member (file-name-nondirectory file)
                                 talktype--status-files)))
                  (nthcdr 2 event))
    (talktype--status-refresh)))

(defun talktype--global-guard ()
  "Keep TalkType's elements visible in the default `global-mode-string'.
A mode-line list whose first element is a symbol is a conditional,
\(SYMBOL THEN ELSE), and one starting with a keyword is a construct
such as (:eval FORM): either drops the elements after it.  A package
that puts its variable first (EMMS's `emms-mode-line-string' after a
reload) thus hid TalkType's elements.  Then the other elements are
wrapped, unchanged, as one element behind an empty string, and
TalkType's follow: they render exactly as before, conditional or not,
and TalkType's show too.  Removing TalkType's elements later leaves
the wrapper, which renders the same."
  (let ((global (default-value 'global-mode-string))
        (ours (list talktype--status-element talktype--mode-line-indicator)))
    (when (and (consp global) (symbolp (car global)))
      (let ((own (seq-filter (lambda (e) (member e ours)) global))
            (rest (seq-remove (lambda (e) (member e ours)) global)))
        (set-default 'global-mode-string (append (list "" rest) own))
        (force-mode-line-update t)))))

(defun talktype--global-add (element)
  "Add ELEMENT to the default `global-mode-string', once."
  (let ((global (default-value 'global-mode-string)))
    (unless (listp global)
      (setq global (list global)))
    (unless (member element global)
      (set-default 'global-mode-string (append global (list element)))))
  (talktype--global-guard))

(defun talktype--global-remove (element)
  "Remove ELEMENT from the default `global-mode-string'."
  (let ((global (default-value 'global-mode-string)))
    (when (listp global)
      (set-default 'global-mode-string (delete element global)))))

(defun talktype--status-stop ()
  "Stop what `talktype-mode' started: timer, watch, processes, element."
  (when (timerp talktype--status-timer)
    (cancel-timer talktype--status-timer))
  (when talktype--status-watch
    (ignore-errors (file-notify-rm-watch talktype--status-watch)))
  (let ((processes talktype--status-processes))
    (setq talktype--status-processes nil
          talktype--status-again nil
          talktype--status-timer nil
          talktype--status-watch nil
          talktype--service-state nil
          talktype--status-listing nil)
    (dolist (entry processes)
      (let* ((process (cdr entry))
             (buffer (process-buffer process))
             (errors (process-get process 'talktype-errors)))
        (when (process-live-p process)
          (delete-process process))
        ;; The stderr pipe is a process of its own: it goes with its buffer.
        (dolist (b (list buffer errors))
          (when (buffer-live-p b)
            (let ((pipe (get-buffer-process b)))
              (when pipe (delete-process pipe)))
            (kill-buffer b))))))
  (dolist (hook '(enable-theme-functions disable-theme-functions))
    (remove-hook hook #'talktype--status-theme-changed))
  (talktype--global-remove talktype--status-element)
  (force-mode-line-update t))

(defun talktype--status-start ()
  "Start `talktype-mode': mode-line element, watch, timer, first reading."
  (unless (talktype--positive-number-p talktype-status-interval)
    (user-error "TalkType: `talktype-status-interval' must be a number \
above 0, not %S" talktype-status-interval))
  (setq talktype--status-reported nil)
  (talktype--global-add talktype--status-element)
  ;; Emacs 29 and later: a theme switch draws the logos anew.
  (dolist (hook '(enable-theme-functions disable-theme-functions))
    (when (boundp hook)
      (add-hook hook #'talktype--status-theme-changed)))
  (talktype--status-watch-start)
  (setq talktype--status-timer
        (run-with-timer talktype-status-interval talktype-status-interval
                        #'talktype--status-tick))
  (talktype--status-refresh))

(defvar talktype-command-map
  (let ((map (make-sparse-keymap)))
    (define-key map "p" #'talktype-switch-profile)
    (define-key map "l" #'talktype-set-language)
    (define-key map "t" #'talktype-toggle-language)
    (define-key map "u" #'talktype-usage)
    (define-key map "d" #'talktype-dispatch)
    (define-key map "z" #'talktype-undo-last)
    map)
  "TalkType's commands, for a prefix key of your choice:
\(define-key talktype-mode-map (kbd \"C-c t\") talktype-command-map)")
(fset 'talktype-command-map talktype-command-map)

(defvar talktype-mode-map (make-sparse-keymap)
  "Keymap of `talktype-mode'; empty, see `talktype-command-map'.")

;;;###autoload
(define-minor-mode talktype-mode
  "Show TalkType's profile and language in the mode line.
The status, ` TT:PROFILE/LANGUAGE', or ` TT:off' while TalkType's
service is not running, goes into `global-mode-string'; mouse-1 or
mouse-3 on it opens a menu (profile, language, usage, services,
logos); `talktype-dispatch' offers the same on the keyboard.  It is
read in the background: the profile and language when a file in
`talktype-config-directory' changes and after
`talktype-switch-profile' and `talktype-set-language', the service
state every `talktype-status-interval' seconds.  Dictation does not
need this mode: TalkType's emacsclient calls work with it off."
  :global t
  :group 'talktype
  :keymap talktype-mode-map
  (talktype--status-stop)
  (when talktype-mode
    ;; A start that fails leaves nothing half-started, and the mode off.
    (condition-case err
        (talktype--status-start)
      (error
       (talktype--status-stop)
       (setq talktype-mode nil)
       (signal (car err) (cdr err))))))

(ignore-errors (talktype--tail-update))

(provide 'talktype)
;;; talktype.el ends here
